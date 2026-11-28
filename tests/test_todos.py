"""Tests for the to-do API. Run them with:   pytest

Each test gets a brand-new, empty database that lives only in memory
(see the `anon` fixture in conftest.py), so the tests never touch your
real todos.db file.
"""

import re

import pytest

from src.database import D1Database, SQLiteDatabase, apply_migrations, get_db
from src.main import app
from tests.conftest import run_db
from tests.fake_d1 import FakeD1Binding


def login_headers(client, username, password="password123"):
    """Register a user, log in, and return the header that proves who they are."""
    client.post("/auth/register", json={"username": username, "password": password})
    response = client.post("/auth/token", data={"username": username, "password": password})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def client(anon):
    """A client logged in as "alice". Every request it makes sends her token."""
    anon.headers.update(login_headers(anon, "alice"))
    return anon


# --- Accounts and login ---------------------------------------------------------


def test_health(anon):
    response = anon.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_root_is_the_web_page(anon):
    """Visiting the site's address on its own shows the web page."""
    page = anon.get("/", follow_redirects=False)
    assert page.status_code == 200
    assert '<div id="root">' in page.text


def test_old_ui_address_redirects_to_root(anon):
    for old in ("/ui", "/ui/"):
        response = anon.get(old, follow_redirects=False)
        assert response.status_code == 307
        assert response.headers["location"] == "/"


def test_unknown_path_is_a_json_404(anon):
    response = anon.get("/no-such-page")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_register_and_me(anon):
    response = anon.post("/auth/register", json={"username": "alice", "password": "password123"})
    assert response.status_code == 201
    assert response.json() == {"id": 1, "username": "alice"}  # no password hash!

    headers = login_headers(anon, "alice")
    assert anon.get("/auth/me", headers=headers).json()["username"] == "alice"


def test_duplicate_username_is_rejected(anon):
    anon.post("/auth/register", json={"username": "alice", "password": "password123"})
    response = anon.post("/auth/register", json={"username": "alice", "password": "different1"})
    assert response.status_code == 409


@pytest.mark.parametrize("username", [
    "\u0410lice",   # Cyrillic A, looks like "Alice"
    "Alice\u200b",  # zero-width space on the end
    "a l i c e",
    "alice\n",
    "al",           # too short
])
def test_username_must_be_letters_digits_and_a_few_symbols(anon, username):
    response = anon.post("/auth/register", json={"username": username, "password": "password123"})
    assert response.status_code == 422


def test_username_may_use_dots_dashes_and_underscores(anon):
    response = anon.post("/auth/register", json={"username": "Ada_L.ove-1", "password": "password123"})
    assert response.status_code == 201


def test_username_keeps_its_capitalization(anon):
    response = anon.post("/auth/register", json={"username": "AliceSmith", "password": "password123"})
    assert response.json()["username"] == "AliceSmith"
    headers = login_headers(anon, "AliceSmith")
    assert anon.get("/auth/me", headers=headers).json()["username"] == "AliceSmith"


def test_username_differing_only_in_case_is_taken(anon):
    anon.post("/auth/register", json={"username": "Alice", "password": "password123"})
    response = anon.post("/auth/register", json={"username": "aLICE", "password": "different1"})
    assert response.status_code == 409


def test_simultaneous_registrations_of_one_name_get_409_not_500(anon, monkeypatch):
    # Two requests for "Alice" and "alice" can both pass the "is it taken?"
    # check before either has saved its account. Pretend that happened.
    from src import auth

    anon.post("/auth/register", json={"username": "Alice", "password": "password123"})

    async def nobody_yet(db, column, value):
        return None

    monkeypatch.setattr(auth, "get_user_by", nobody_yet)
    response = anon.post("/auth/register", json={"username": "alice", "password": "different1"})
    assert response.status_code == 409
    monkeypatch.undo()
    assert anon.post("/auth/token", data={"username": "alice", "password": "password123"}).status_code == 200


def test_registration_failing_for_another_reason_is_not_called_taken(anon, db):
    # Say a later migration adds a required column that register() doesn't
    # fill in. That must surface as an error, not as "That username is taken".
    import sqlite3

    run_db(db.run("ALTER TABLE user ADD COLUMN email VARCHAR CHECK (email IS NOT NULL)"))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        anon.post("/auth/register", json={"username": "alice", "password": "password123"})


def test_login_ignores_username_case(anon):
    anon.post("/auth/register", json={"username": "Alice", "password": "password123"})
    response = anon.post("/auth/token", data={"username": "alice", "password": "password123"})
    assert response.status_code == 200
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    assert anon.get("/auth/me", headers=headers).json()["username"] == "Alice"


def test_delete_account_ignores_username_case(anon):
    anon.post("/auth/register", json={"username": "Alice", "password": "password123"})
    assert delete_account(anon, "ALICE").status_code == 204
    assert anon.post("/auth/token", data={"username": "Alice", "password": "password123"}).status_code == 401


def test_short_password_is_rejected(anon):
    response = anon.post("/auth/register", json={"username": "alice", "password": "short"})
    assert response.status_code == 422


def test_wrong_password_is_rejected(anon):
    anon.post("/auth/register", json={"username": "alice", "password": "password123"})
    response = anon.post("/auth/token", data={"username": "alice", "password": "wrong-password"})
    assert response.status_code == 401
    response = anon.post("/auth/token", data={"username": "nobody", "password": "password123"})
    assert response.status_code == 401


def test_todos_need_a_login(anon):
    assert anon.get("/todos").status_code == 401
    assert anon.post("/todos", json={"title": "Sneaky"}).status_code == 401
    bad = {"Authorization": "Bearer not-a-real-token"}
    assert anon.get("/todos", headers=bad).status_code == 401


def test_users_only_see_their_own_todos(anon):
    alice = login_headers(anon, "alice")
    bob = login_headers(anon, "bob")
    anon.post("/todos", json={"title": "Alice's task"}, headers=alice)
    anon.post("/todos", json={"title": "Bob's task"}, headers=bob)

    assert [t["title"] for t in anon.get("/todos", headers=alice).json()] == ["Alice's task"]
    assert [t["title"] for t in anon.get("/todos", headers=bob).json()] == ["Bob's task"]


def test_users_cannot_touch_each_others_todos(anon):
    alice = login_headers(anon, "alice")
    bob = login_headers(anon, "bob")
    todo_id = anon.post("/todos", json={"title": "Alice's task"}, headers=alice).json()["id"]

    # To Bob, Alice's to-do looks exactly like one that doesn't exist.
    assert anon.get(f"/todos/{todo_id}", headers=bob).status_code == 404
    assert anon.patch(f"/todos/{todo_id}", json={"done": True}, headers=bob).status_code == 404
    assert anon.delete(f"/todos/{todo_id}", headers=bob).status_code == 404
    # ...and it's unchanged for Alice.
    assert anon.get(f"/todos/{todo_id}", headers=alice).json()["done"] is False


# --- To-dos (as a logged-in user) -----------------------------------------------


def test_create_and_read_todo(client):
    response = client.post("/todos", json={"title": "Learn FastAPI"})
    assert response.status_code == 201
    created = response.json()
    assert created == {
        "id": 1,
        "title": "Learn FastAPI",
        "description": None,
        "done": False,
        "latitude": None,
        "longitude": None,
        "due_at": None,
        "is_public": False,
    }

    response = client.get("/todos/1")
    assert response.status_code == 200
    assert response.json() == created


def test_list_and_filter_todos(client):
    client.post("/todos", json={"title": "A"})
    client.post("/todos", json={"title": "B", "done": True})

    assert len(client.get("/todos").json()) == 2
    done = client.get("/todos", params={"done": True}).json()
    assert [t["title"] for t in done] == ["B"]


def test_pagination(client):
    for i in range(5):
        client.post("/todos", json={"title": f"Item {i}"})
    page = client.get("/todos", params={"limit": 2, "offset": 2}).json()
    assert [t["title"] for t in page] == ["Item 2", "Item 3"]


def test_update_todo_only_changes_sent_fields(client):
    client.post("/todos", json={"title": "Write tests", "description": "pytest"})
    response = client.patch("/todos/1", json={"done": True})
    assert response.status_code == 200
    body = response.json()
    assert body["done"] is True
    assert body["title"] == "Write tests"
    assert body["description"] == "pytest"


def test_delete_todo(client):
    client.post("/todos", json={"title": "Temporary"})
    assert client.delete("/todos/1").status_code == 204
    assert client.get("/todos/1").status_code == 404


def test_missing_todo_returns_404(client):
    assert client.get("/todos/999").status_code == 404
    assert client.patch("/todos/999", json={"done": True}).status_code == 404
    assert client.delete("/todos/999").status_code == 404


def test_empty_title_is_rejected(client):
    response = client.post("/todos", json={"title": ""})
    assert response.status_code == 422
    response = client.patch("/todos/1", json={"title": ""})
    assert response.status_code == 422


# --- Order ----------------------------------------------------------------------


def titles(client, **params):
    return [t["title"] for t in client.get("/todos", params=params).json()]


def test_open_todos_come_before_done_ones(client):
    client.post("/todos", json={"title": "A"})
    client.post("/todos", json={"title": "B"})
    client.post("/todos", json={"title": "C"})
    client.patch("/todos/1", json={"done": True})
    assert titles(client) == ["B", "C", "A"]


def test_new_todos_go_to_the_end(client):
    for title in ["A", "B", "C"]:
        client.post("/todos", json={"title": title})
    assert titles(client) == ["A", "B", "C"]


def test_reorder_all(client):
    for title in ["A", "B", "C"]:
        client.post("/todos", json={"title": title})
    assert client.put("/todos/order", json={"ids": [3, 1, 2]}).status_code == 204
    assert titles(client) == ["C", "A", "B"]


def test_reorder_some_leaves_the_rest_in_place(client):
    for title in ["A", "B", "C", "D"]:
        client.post("/todos", json={"title": title})
    # Swap B and D only. A and C keep their places.
    assert client.put("/todos/order", json={"ids": [4, 2]}).status_code == 204
    assert titles(client) == ["A", "D", "C", "B"]


def test_reorder_rejects_bad_ids(client):
    client.post("/todos", json={"title": "A"})
    client.post("/todos", json={"title": "B"})
    assert client.put("/todos/order", json={"ids": [1, 1]}).status_code == 422
    assert client.put("/todos/order", json={"ids": [1, 999]}).status_code == 404
    assert client.put("/todos/order", json={"ids": []}).status_code == 422
    assert titles(client) == ["A", "B"]  # nothing changed


def test_cannot_reorder_someone_elses_todos(anon):
    alice = login_headers(anon, "alice")
    bob = login_headers(anon, "bob")
    anon.post("/todos", json={"title": "A1"}, headers=alice)
    anon.post("/todos", json={"title": "A2"}, headers=alice)
    response = anon.put("/todos/order", json={"ids": [2, 1]}, headers=bob)
    assert response.status_code == 404


@pytest.fixture
def d1_client(anon):
    """Like `client`, but the app talks to the D1 stand-in (tests/fake_d1.py)
    instead of plain SQLite, so D1's limits apply, like on Cloudflare."""
    local = SQLiteDatabase(":memory:")
    apply_migrations(local)

    async def get_d1_db():
        yield D1Database(FakeD1Binding(local.connection))

    app.dependency_overrides[get_db] = get_d1_db  # replaces anon's SQLite one
    anon.headers.update(login_headers(anon, "alice"))
    yield anon
    local.close()


def test_reorder_many_todos_on_d1(d1_client):
    """D1 allows at most 100 bound values per query. Reordering a full list
    (MAX_TODOS_PER_USER to-dos, plus the user's id makes 101 values if each
    id got its own ?) must still work, so the endpoint can't send one ? per id."""
    from src.main import MAX_TODOS_PER_USER

    count = MAX_TODOS_PER_USER
    for n in range(count):
        assert d1_client.post("/todos", json={"title": f"T{n}"}).status_code == 201
    ids = list(range(count, 0, -1))  # reverse the whole list
    assert d1_client.put("/todos/order", json={"ids": ids}).status_code == 204
    assert titles(d1_client, limit=1000) == [f"T{n}" for n in range(count - 1, -1, -1)]

    # The checks still work with a long list: a missing id is a 404.
    assert d1_client.put("/todos/order", json={"ids": ids + [999]}).status_code == 404


def test_reorder_rejects_too_many_ids(client):
    """More ids than anyone could have on one page is refused up front."""
    response = client.put("/todos/order", json={"ids": list(range(1, 1002))})
    assert response.status_code == 422


# --- Map pins -------------------------------------------------------------------


def test_location_is_optional(client):
    todo = client.post("/todos", json={"title": "No pin"}).json()
    assert todo["latitude"] is None and todo["longitude"] is None


def test_create_with_location(client):
    response = client.post("/todos", json={"title": "Post office", "latitude": 51.5, "longitude": -0.12})
    assert response.status_code == 201
    assert (response.json()["latitude"], response.json()["longitude"]) == (51.5, -0.12)


def test_pin_move_and_unpin(client):
    client.post("/todos", json={"title": "Bank"})
    pinned = client.patch("/todos/1", json={"latitude": 40.7, "longitude": -74.0}).json()
    assert (pinned["latitude"], pinned["longitude"]) == (40.7, -74.0)

    # Changing other fields leaves the pin alone.
    assert client.patch("/todos/1", json={"done": True}).json()["latitude"] == 40.7

    unpinned = client.patch("/todos/1", json={"latitude": None, "longitude": None}).json()
    assert unpinned["latitude"] is None and unpinned["longitude"] is None


def test_half_a_location_is_rejected(client):
    assert client.post("/todos", json={"title": "X", "latitude": 10}).status_code == 422
    client.post("/todos", json={"title": "Y", "latitude": 1, "longitude": 2})
    # Removing only one half would leave a broken pin.
    assert client.patch("/todos/1", json={"latitude": None}).status_code == 422
    assert client.get("/todos/1").json()["latitude"] == 1


def test_out_of_range_location_is_rejected(client):
    assert client.post("/todos", json={"title": "X", "latitude": 91, "longitude": 0}).status_code == 422
    assert client.post("/todos", json={"title": "X", "latitude": 0, "longitude": 181}).status_code == 422


# --- Due dates ------------------------------------------------------------------


def test_due_date_is_optional_and_sent_back_in_utc(client):
    assert client.post("/todos", json={"title": "Whenever"}).json()["due_at"] is None
    todo = client.post("/todos", json={"title": "Dentist", "due_at": "2026-12-01T10:30:00+01:00"}).json()
    assert todo["due_at"] == "2026-12-01T09:30:00Z"  # converted to UTC
    assert client.get(f"/todos/{todo['id']}").json()["due_at"] == "2026-12-01T09:30:00Z"


def test_change_and_remove_due_date(client):
    client.post("/todos", json={"title": "Dentist"})
    assert client.patch("/todos/1", json={"due_at": "2026-12-02T08:00:00Z"}).json()["due_at"] == "2026-12-02T08:00:00Z"
    assert client.patch("/todos/1", json={"done": True}).json()["due_at"] == "2026-12-02T08:00:00Z"
    assert client.patch("/todos/1", json={"due_at": None}).json()["due_at"] is None


def test_bad_due_date_is_rejected(client):
    assert client.post("/todos", json={"title": "X", "due_at": "next tuesday"}).status_code == 422


# --- Public pins ----------------------------------------------------------------


def test_only_pinned_todos_can_be_public(client):
    assert client.post("/todos", json={"title": "X", "is_public": True}).status_code == 422
    client.post("/todos", json={"title": "Y"})
    assert client.patch("/todos/1", json={"is_public": True}).status_code == 422


def test_unpinning_makes_a_todo_private(client):
    client.post("/todos", json={"title": "Park", "latitude": 1, "longitude": 2, "is_public": True})
    todo = client.patch("/todos/1", json={"latitude": None, "longitude": None}).json()
    assert todo["is_public"] is False
    # Pinning it again doesn't make it public again by itself.
    assert client.patch("/todos/1", json={"latitude": 3, "longitude": 4}).json()["is_public"] is False


def test_public_pins_show_everyones_public_pins_with_usernames(anon):
    alice = login_headers(anon, "alice")
    bob = login_headers(anon, "bob")
    anon.post("/todos", json={"title": "Alice public", "description": "Come along",
                              "latitude": 1, "longitude": 2, "is_public": True}, headers=alice)
    anon.post("/todos", json={"title": "Alice private", "latitude": 3, "longitude": 4}, headers=alice)
    anon.post("/todos", json={"title": "Alice unpinned"}, headers=alice)
    anon.post("/todos", json={"title": "Bob public", "latitude": 5, "longitude": 6,
                              "is_public": True, "due_at": "2026-12-01T09:00:00Z"}, headers=bob)

    pins = anon.get("/pins/public", headers=bob).json()
    assert [(p["title"], p["username"]) for p in pins] == [("Alice public", "alice"), ("Bob public", "bob")]
    assert pins[0]["description"] == "Come along"
    assert pins[1]["due_at"] == "2026-12-01T09:00:00Z"
    assert "user_id" not in pins[0] and "hashed_password" not in pins[0]

    # Making it private takes it off everyone's map.
    anon.patch("/todos/1", json={"is_public": False}, headers=alice)
    assert [p["title"] for p in anon.get("/pins/public", headers=bob).json()] == ["Bob public"]


def test_public_pins_need_a_login(anon):
    assert anon.get("/pins/public").status_code == 401


def test_cannot_make_someone_elses_todo_public(anon):
    alice = login_headers(anon, "alice")
    bob = login_headers(anon, "bob")
    anon.post("/todos", json={"title": "Secret", "latitude": 1, "longitude": 2}, headers=alice)
    assert anon.patch("/todos/1", json={"is_public": True}, headers=bob).status_code == 404
    assert anon.get("/pins/public", headers=alice).json() == []


# --- Limits on to-dos and pins ----------------------------------------------------


def add_rows(db, username, count, pinned=False, public=False):
    """Put `count` to-dos straight into the database for one user. Much
    faster than sending hundreds of requests through the API."""
    user_id = run_db(db.first("SELECT id FROM user WHERE username = ?", username))["id"]
    top = run_db(db.first("SELECT max(position) AS top FROM todo WHERE user_id = ?", user_id))["top"]
    start = 0 if top is None else top + 1
    lat, lng = (1, 2) if pinned else (None, None)
    run_db(db.batch([
        ("INSERT INTO todo (title, done, latitude, longitude, is_public, user_id, position)"
         " VALUES (?, ?, ?, ?, ?, ?, ?)", (f"Row {i}", False, lat, lng, public, user_id, start + i))
        for i in range(count)
    ]))


def test_users_can_have_at_most_100_todos(client, db):
    add_rows(db, "alice", 100)
    response = client.post("/todos", json={"title": "One too many"})
    assert response.status_code == 403
    assert "100 to-dos" in response.json()["detail"]
    # Deleting one makes room again.
    client.delete("/todos/1")
    assert client.post("/todos", json={"title": "Fits now"}).status_code == 201


def test_users_can_have_at_most_20_pins_when_creating(client, db):
    add_rows(db, "alice", 20, pinned=True)
    response = client.post("/todos", json={"title": "Pin 21", "latitude": 3, "longitude": 4})
    assert response.status_code == 403
    assert "20 pins" in response.json()["detail"]
    # A to-do without a location still fits.
    assert client.post("/todos", json={"title": "No pin"}).status_code == 201


def test_users_can_have_at_most_20_pins_when_pinning(client, db):
    add_rows(db, "alice", 20, pinned=True)
    unpinned = client.post("/todos", json={"title": "Bank"}).json()["id"]
    response = client.patch(f"/todos/{unpinned}", json={"latitude": 3, "longitude": 4})
    assert response.status_code == 403
    assert client.get(f"/todos/{unpinned}").json()["latitude"] is None
    # Moving or editing a pin you already have is fine at the limit.
    assert client.patch("/todos/1", json={"latitude": 5, "longitude": 6}).status_code == 200
    assert client.patch("/todos/1", json={"title": "Renamed"}).status_code == 200
    # Removing one pin frees a place for another.
    client.patch("/todos/1", json={"latitude": None, "longitude": None})
    assert client.patch(f"/todos/{unpinned}", json={"latitude": 3, "longitude": 4}).status_code == 200


def test_users_can_have_at_most_10_public_pins(client, db):
    add_rows(db, "alice", 10, pinned=True, public=True)
    response = client.post("/todos", json={"title": "Public 11", "latitude": 3, "longitude": 4, "is_public": True})
    assert response.status_code == 403
    assert "10 public pins" in response.json()["detail"]
    # A private pin still fits, but can't be made public...
    private = client.post("/todos", json={"title": "Private", "latitude": 3, "longitude": 4}).json()["id"]
    assert client.patch(f"/todos/{private}", json={"is_public": True}).status_code == 403
    # ...while the public ones can still be edited.
    assert client.patch("/todos/1", json={"title": "Renamed"}).status_code == 200
    # Making one private frees a place.
    client.patch("/todos/1", json={"is_public": False})
    assert client.patch(f"/todos/{private}", json={"is_public": True}).status_code == 200


def test_limits_are_per_user(anon, db):
    alice = login_headers(anon, "alice")
    bob = login_headers(anon, "bob")
    add_rows(db, "alice", 100)
    assert anon.post("/todos", json={"title": "Alice"}, headers=alice).status_code == 403
    body = {"title": "Bob", "latitude": 1, "longitude": 2, "is_public": True}
    assert anon.post("/todos", json=body, headers=bob).status_code == 201


def test_public_pins_list_is_capped_to_the_newest_1000(client, db):
    # Straight into the database, past every per-user limit, to fill the map.
    add_rows(db, "alice", 1005, pinned=True, public=True)
    pins = client.get("/pins/public").json()
    ids = [p["id"] for p in pins]
    assert len(ids) == 1000
    # The newest 1000 (the 5 oldest are left out), still oldest first.
    assert ids == list(range(6, 1006))


# --- Admins, removed pins and notices -------------------------------------------


@pytest.fixture
def mod(anon, db):
    """Three users: admin "ada", and "alice" and "bob" who post public pins.
    Returns (client, headers by name)."""
    from src.make_admin import set_admin

    users = {name: login_headers(anon, name) for name in ["ada", "alice", "bob"]}
    assert run_db(set_admin(db, "ada", True))
    return anon, users


def pin(client, headers, title, public=True):
    body = {"title": title, "description": f"About {title}", "latitude": 1, "longitude": 2, "is_public": public}
    return client.post("/todos", json=body, headers=headers).json()["id"]


def test_me_says_who_is_admin(mod):
    client, h = mod
    assert client.get("/auth/me", headers=h["ada"]).json()["is_admin"] is True
    me = client.get("/auth/me", headers=h["alice"]).json()
    assert me["is_admin"] is False and me["public_ban_until"] is None


def test_make_admin_ignores_username_case(anon, db):
    from src.make_admin import set_admin

    headers = login_headers(anon, "Ada")
    assert run_db(set_admin(db, "ada", True))
    assert anon.get("/auth/me", headers=headers).json()["is_admin"] is True


def test_make_admin_refuses_a_name_two_accounts_share(tmp_path):
    # Only possible before migration 0003, which makes such names unique.
    import shutil

    from src.database import MIGRATIONS_DIR, SQLiteDatabase, apply_migrations
    from src.make_admin import set_admin

    for name in ["0001_initial.sql", "0002_login_failures.sql"]:
        shutil.copy(MIGRATIONS_DIR / name, tmp_path / name)
    old = SQLiteDatabase(":memory:")
    apply_migrations(old, tmp_path)
    run_db(old.run("INSERT INTO user (username, hashed_password, token_salt) VALUES ('Alice', 'h', 's'), ('alice', 'h', 's')"))

    with pytest.raises(ValueError, match="Alice, alice"):
        run_db(set_admin(old, "ALICE", True))
    assert run_db(old.all("SELECT username FROM user WHERE is_admin")) == []
    old.close()


def test_make_admin_command_explains_a_failed_migration(tmp_path, monkeypatch):
    # A todos.db from before 0003 with two names differing only in case:
    # the command should say what to do, not print a traceback.
    import shutil
    import sys

    from src import make_admin
    from src.database import MIGRATIONS_DIR, SQLiteDatabase, apply_migrations

    old_migrations = tmp_path / "old"
    old_migrations.mkdir()
    for name in ["0001_initial.sql", "0002_login_failures.sql"]:
        shutil.copy(MIGRATIONS_DIR / name, old_migrations / name)
    path = tmp_path / "todos.db"
    old = SQLiteDatabase(path)
    apply_migrations(old, old_migrations)
    run_db(old.run("INSERT INTO user (username, hashed_password, token_salt) VALUES ('Alice', 'h', 's'), ('alice', 'h', 's')"))
    old.close()

    monkeypatch.setattr(make_admin, "LOCAL_DATABASE", str(path))
    monkeypatch.setattr(sys, "argv", ["make_admin", "alice"])
    with pytest.raises(SystemExit, match="0003_username_nocase.sql"):
        make_admin.main()


def test_make_admin_reports_unknown_users(db):
    from src.make_admin import set_admin

    assert run_db(set_admin(db, "nobody", True)) is False


def test_only_admins_can_remove_pins(mod):
    client, h = mod
    pin_id = pin(client, h["alice"], "Park")
    response = client.request("DELETE", f"/admin/pins/{pin_id}", json={"reason": "No"}, headers=h["bob"])
    assert response.status_code == 403
    assert client.get(f"/todos/{pin_id}", headers=h["alice"]).status_code == 200


def test_admin_can_only_remove_public_pins(mod):
    client, h = mod
    private_id = pin(client, h["alice"], "Home", public=False)
    response = client.request("DELETE", f"/admin/pins/{private_id}", json={"reason": "x"}, headers=h["ada"])
    assert response.status_code == 404
    response = client.request("DELETE", "/admin/pins/999", json={"reason": "x"}, headers=h["ada"])
    assert response.status_code == 404


def test_removal_needs_a_reason(mod):
    client, h = mod
    pin_id = pin(client, h["alice"], "Park")
    response = client.request("DELETE", f"/admin/pins/{pin_id}", json={"reason": ""}, headers=h["ada"])
    assert response.status_code == 422


def test_removing_a_pin_deletes_it_and_leaves_a_notice(mod):
    client, h = mod
    pin_id = pin(client, h["alice"], "Park")
    response = client.request("DELETE", f"/admin/pins/{pin_id}", json={"reason": "Spam"}, headers=h["ada"])
    assert response.status_code == 204

    assert client.get(f"/todos/{pin_id}", headers=h["alice"]).status_code == 404
    assert client.get("/pins/public", headers=h["bob"]).json() == []

    notices = client.get("/notices", headers=h["alice"]).json()
    assert [(n["pin_title"], n["reason"], n["ban_until"]) for n in notices] == [("Park", "Spam", None)]
    assert client.get("/notices", headers=h["bob"]).json() == []  # only the owner sees it

    # No ban: alice can still post public pins.
    assert client.post("/todos", json={"title": "New", "latitude": 1, "longitude": 2, "is_public": True},
                       headers=h["alice"]).status_code == 201


def test_dismissed_notices_dont_come_back(mod):
    client, h = mod
    pin_id = pin(client, h["alice"], "Park")
    client.request("DELETE", f"/admin/pins/{pin_id}", json={"reason": "Spam"}, headers=h["ada"])
    notice_id = client.get("/notices", headers=h["alice"]).json()[0]["id"]

    assert client.post(f"/notices/{notice_id}/dismiss", headers=h["bob"]).status_code == 404  # not bob's
    assert client.post(f"/notices/{notice_id}/dismiss", headers=h["alice"]).status_code == 204
    assert client.get("/notices", headers=h["alice"]).json() == []


def test_ban_blocks_public_pins_until_it_ends(mod):
    client, h = mod
    first = pin(client, h["alice"], "Park")
    second = pin(client, h["alice"], "Cafe")
    response = client.request("DELETE", f"/admin/pins/{first}", json={"reason": "Spam", "ban_days": 7},
                              headers=h["ada"])
    assert response.status_code == 204

    notice = client.get("/notices", headers=h["alice"]).json()[0]
    assert notice["ban_until"] is not None
    assert client.get("/auth/me", headers=h["alice"]).json()["public_ban_until"] == notice["ban_until"]

    # Her other public pin was made private, and she can't make it public again...
    assert client.get(f"/todos/{second}", headers=h["alice"]).json()["is_public"] is False
    assert client.get("/pins/public", headers=h["bob"]).json() == []
    assert client.patch(f"/todos/{second}", json={"is_public": True}, headers=h["alice"]).status_code == 403
    assert client.post("/todos", json={"title": "X", "latitude": 1, "longitude": 2, "is_public": True},
                       headers=h["alice"]).status_code == 403
    # ...but everything else still works.
    assert client.post("/todos", json={"title": "Private one", "latitude": 1, "longitude": 2},
                       headers=h["alice"]).status_code == 201
    assert client.patch(f"/todos/{second}", json={"done": True}, headers=h["alice"]).status_code == 200


def test_ban_ends(mod, db):
    from datetime import datetime, timedelta, timezone

    client, h = mod
    pin_id = pin(client, h["alice"], "Park")
    client.request("DELETE", f"/admin/pins/{pin_id}", json={"reason": "x", "ban_days": 1}, headers=h["ada"])

    # Pretend the ban ended an hour ago.
    an_hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
    run_db(db.run("UPDATE user SET public_ban_until = ? WHERE username = 'alice'", an_hour_ago))

    assert client.post("/todos", json={"title": "Back", "latitude": 1, "longitude": 2, "is_public": True},
                       headers=h["alice"]).status_code == 201


# --- Deleting an account --------------------------------------------------------


def delete_account(client, username, password="password123"):
    return client.post("/auth/delete-account", json={"username": username, "password": password})


def test_delete_account_wipes_everything_it_owns(mod, db):
    client, h = mod
    pin(client, h["alice"], "Public park")                # public pin
    pin(client, h["alice"], "Home", public=False)         # private pin
    client.post("/todos", json={"title": "Plain task"}, headers=h["alice"])
    removed = pin(client, h["alice"], "Spam")
    client.request("DELETE", f"/admin/pins/{removed}", json={"reason": "x"}, headers=h["ada"])  # a notice
    bobs = pin(client, h["bob"], "Bob's pin")

    assert delete_account(client, "alice").status_code == 204

    assert run_db(db.first("SELECT * FROM user WHERE username = 'alice'")) is None
    alice_left = run_db(db.all("SELECT * FROM todo WHERE title IN ('Public park', 'Home', 'Plain task')"))
    assert alice_left == []
    assert run_db(db.all("SELECT * FROM notice")) == []

    # Her public pin is gone from everyone's map; bob's things are untouched.
    assert [p["title"] for p in client.get("/pins/public", headers=h["bob"]).json()] == ["Bob's pin"]
    assert client.get(f"/todos/{bobs}", headers=h["bob"]).status_code == 200
    # Her old login no longer works.
    assert client.get("/todos", headers=h["alice"]).status_code == 401
    assert client.post("/auth/token", data={"username": "alice", "password": "password123"}).status_code == 401


def test_delete_account_needs_the_right_password(mod):
    client, h = mod
    client.post("/todos", json={"title": "Keep me"}, headers=h["alice"])
    assert delete_account(client, "alice", "wrong-password").status_code == 401
    assert delete_account(client, "nobody").status_code == 401
    assert [t["title"] for t in client.get("/todos", headers=h["alice"]).json()] == ["Keep me"]


def test_username_is_free_again_after_deleting(anon):
    old = login_headers(anon, "alice")
    assert delete_account(anon, "alice").status_code == 204
    new = login_headers(anon, "alice", "a-new-password")
    assert anon.get("/auth/me", headers=new).json()["username"] == "alice"
    # SQLite may give the new account the old id; the old token still mustn't work.
    assert anon.get("/todos", headers=old).status_code == 401


# --- Bad input that used to crash the server (500) ------------------------------


def test_null_title_or_done_is_rejected_not_a_crash(client):
    client.post("/todos", json={"title": "A"})
    assert client.patch("/todos/1", json={"title": None}).status_code == 422
    assert client.patch("/todos/1", json={"done": None}).status_code == 422
    assert client.get("/todos/1").json()["title"] == "A"


def test_not_a_number_location_is_rejected(client):
    for bad in ["NaN", "Infinity", "-Infinity"]:
        body = '{"title": "x", "latitude": %s, "longitude": 1}' % bad
        response = client.post("/todos", content=body, headers={"Content-Type": "application/json"})
        assert response.status_code == 422, bad


def test_description_has_a_length_limit(client):
    assert client.post("/todos", json={"title": "x", "description": "y" * 2000}).status_code == 201
    assert client.post("/todos", json={"title": "x", "description": "y" * 2001}).status_code == 422
    assert client.patch("/todos/1", json={"description": "y" * 2001}).status_code == 422


def test_list_limit_is_bounded(client):
    assert client.get("/todos", params={"limit": 0}).status_code == 422
    assert client.get("/todos", params={"limit": -1}).status_code == 422
    assert client.get("/todos", params={"limit": 1001}).status_code == 422
    assert client.get("/todos", params={"offset": -1}).status_code == 422
    assert client.get("/todos", params={"limit": 1000}).status_code == 200


# --- Login rate limiting --------------------------------------------------------


def bad_login(client, username="alice"):
    return client.post("/auth/token", data={"username": username, "password": "wrong-password"})


def test_too_many_failed_logins_are_blocked(anon):
    anon.post("/auth/register", json={"username": "alice", "password": "password123"})
    for _ in range(5):
        assert bad_login(anon).status_code == 401
    blocked = bad_login(anon)
    assert blocked.status_code == 429
    assert "Try again in 15 minutes" in blocked.json()["detail"]
    assert int(blocked.headers["Retry-After"]) > 0
    # Even the right password is refused while blocked.
    right = anon.post("/auth/token", data={"username": "alice", "password": "password123"})
    assert right.status_code == 429
    # Account deletion is guarded by the same limit.
    gone = anon.post("/auth/delete-account", json={"username": "alice", "password": "password123"})
    assert gone.status_code == 429


def test_a_successful_login_clears_the_count(anon):
    anon.post("/auth/register", json={"username": "alice", "password": "password123"})
    for _ in range(4):
        bad_login(anon)
    login_headers(anon, "alice")  # gets it right on the 5th try
    for _ in range(5):
        assert bad_login(anon).status_code == 401  # a fresh allowance


def test_one_address_cant_try_many_accounts(anon):
    for i in range(6):  # 6 usernames x 5 tries = 30, the per-address limit
        for _ in range(5):
            bad_login(anon, f"user{i}")
    assert bad_login(anon, "someone-new").status_code == 429


def test_parallel_guesses_cant_get_round_the_limit(anon):
    """Many wrong guesses sent at the same moment still get only 5 real
    password checks; the rest are refused with 429. httpx.AsyncClient sends
    them all at once to the app (TestClient can only send one at a time)."""
    import asyncio

    import httpx

    anon.post("/auth/register", json={"username": "alice", "password": "password123"})

    async def guess_all_at_once():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await asyncio.gather(*(
                client.post("/auth/token", data={"username": "alice", "password": "wrong-password"})
                for _ in range(20)
            ))

    codes = [response.status_code for response in asyncio.run(guess_all_at_once())]
    assert codes.count(401) == 5
    assert codes.count(429) == 15


def test_local_server_ignores_a_made_up_address_header(anon):
    """Only Cloudflare sets CF-Connecting-IP. Without Cloudflare in front,
    anyone could send it, so a local server must not believe it."""
    anon.post("/auth/register", json={"username": "alice", "password": "password123"})
    for i in range(5):
        anon.post("/auth/token", data={"username": "alice", "password": "wrong-password"},
                  headers={"CF-Connecting-IP": f"10.0.0.{i}"})
    assert bad_login(anon).status_code == 429


# --- Registration rate limiting -------------------------------------------------


def register(client, username, **kwargs):
    return client.post("/auth/register", json={"username": username, "password": "password123"}, **kwargs)


def test_too_many_registrations_are_blocked(anon):
    assert register(anon, "alice").status_code == 201
    assert register(anon, "alice").status_code == 409  # a refused one still counts
    for i in range(3):
        assert register(anon, f"user{i}").status_code == 201
    blocked = register(anon, "one-too-many")
    assert blocked.status_code == 429
    assert "Too many new accounts" in blocked.json()["detail"]
    assert "Try again in 60 minutes" in blocked.json()["detail"]
    assert int(blocked.headers["Retry-After"]) > 0
    # Logging in to the accounts already made still works.
    assert anon.post("/auth/token", data={"username": "alice", "password": "password123"}).status_code == 200


def test_blocked_registration_doesnt_hash_the_password(anon, monkeypatch):
    """Hashing is the expensive part, so the limit is checked before it."""
    from src import passwords

    hashed = []
    real_hash = passwords.hash_password

    async def counting_hash(password):
        hashed.append(password)
        return await real_hash(password)

    monkeypatch.setattr(passwords, "hash_password", counting_hash)
    for i in range(5):
        register(anon, f"user{i}")
    assert len(hashed) == 5
    assert register(anon, "one-too-many").status_code == 429
    assert len(hashed) == 5  # no hash for the refused attempt


def test_worker_limits_registrations_per_visitor(anon):
    from fastapi.testclient import TestClient

    worker = TestClient(as_worker(app, WorkerEnv(SECRET_KEY="worker-secret-0123456789abcdef0123456789")))
    for i in range(5):
        assert register(worker, f"bot{i}", headers={"CF-Connecting-IP": "203.0.113.9"}).status_code == 201
    assert register(worker, "bot5", headers={"CF-Connecting-IP": "203.0.113.9"}).status_code == 429
    assert register(worker, "ada", headers={"CF-Connecting-IP": "198.51.100.7"}).status_code == 201


# --- The web page -------------------------------------------------------------

def test_page_caching_headers(anon):
    """The React page is re-checked on every visit; its hashed assets are cached for good."""
    page = anon.get("/")
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-cache"
    asset = re.search(r'"/(assets/[\w.-]+\.js)"', page.text).group(1)
    response = anon.get(f"/{asset}")
    assert response.status_code == 200
    assert "immutable" in response.headers["cache-control"]
    assert anon.get("/tile-sw.js").headers["cache-control"] == "no-cache"


# --- Values going in and out of the database ---------------------------------------


def test_booleans_are_json_booleans(client):
    """SQLite stores true/false as 1/0; the API must still send true/false."""
    todo_id = client.post("/todos", json={"title": "Check"}).json()["id"]
    for body in (client.get(f"/todos/{todo_id}").json(), client.get("/todos").json()[0]):
        assert body["done"] is False
        assert body["is_public"] is False


def test_sql_looking_title_is_stored_verbatim(client):
    title = "'); DROP TABLE todo; --"
    todo_id = client.post("/todos", json={"title": title}).json()["id"]
    assert client.get(f"/todos/{todo_id}").json()["title"] == title
    assert client.get("/todos").status_code == 200


def test_removing_due_date_stores_null(client, db):
    todo_id = client.post("/todos", json={"title": "Dated", "due_at": "2026-12-01T09:30:00Z"}).json()["id"]
    assert client.patch(f"/todos/{todo_id}", json={"due_at": None}).status_code == 200
    assert client.get(f"/todos/{todo_id}").json()["due_at"] is None
    assert run_db(db.first("SELECT due_at FROM todo WHERE id = ?", todo_id)) == {"due_at": None}


def test_headers_file_is_not_served(anon):
    """src/static/_headers holds Cloudflare's caching rules. Cloudflare never
    serves it, so the local server doesn't either."""
    assert anon.get("/_headers").status_code == 404


# --- The secret key on a Worker ----------------------------------------------------


class WorkerEnv:
    """Stands in for a Worker's `env`: secrets arrive with each request."""

    def __init__(self, **values):
        self.__dict__.update(values)


def as_worker(app_, env):
    """Wrap the app so every request carries `env`, the way Cloudflare's
    ASGI adapter puts it in request.scope["env"]."""

    async def wrapped(scope, receive, send):
        scope["env"] = env
        scope.pop("client", None)  # the adapter doesn't say who the visitor is
        await app_(scope, receive, send)

    return wrapped


def test_worker_signs_tokens_with_its_secret(anon):
    import jwt
    from fastapi.testclient import TestClient

    worker = TestClient(as_worker(app, WorkerEnv(SECRET_KEY="worker-secret-0123456789abcdef0123456789")))
    worker.post("/auth/register", json={"username": "ada", "password": "password123"})
    token = worker.post("/auth/token", data={"username": "ada", "password": "password123"}).json()["access_token"]
    assert jwt.decode(token, "worker-secret-0123456789abcdef0123456789", algorithms=["HS256"])["sub"] == "1"
    assert worker.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_worker_without_secret_says_so(anon):
    from fastapi.testclient import TestClient

    worker = TestClient(as_worker(app, WorkerEnv()), raise_server_exceptions=False)
    worker.post("/auth/register", json={"username": "ada", "password": "password123"})
    response = worker.post("/auth/token", data={"username": "ada", "password": "password123"})
    assert response.status_code == 500
    assert "SECRET_KEY" in response.json()["detail"]


def worker_login(worker, address, password="wrong-password"):
    return worker.post("/auth/token", data={"username": "ada", "password": password},
                       headers={"CF-Connecting-IP": address})


def test_worker_tells_visitors_apart_by_their_address(anon):
    """On a Worker the visitor's address only arrives in Cloudflare's
    CF-Connecting-IP header. Without it, everyone would share one count, and
    a stranger's wrong guesses would lock out the real user."""
    from fastapi.testclient import TestClient

    worker = TestClient(as_worker(app, WorkerEnv(SECRET_KEY="worker-secret-0123456789abcdef0123456789")))
    worker.post("/auth/register", json={"username": "ada", "password": "password123"})
    for _ in range(5):
        assert worker_login(worker, "203.0.113.9").status_code == 401
    assert worker_login(worker, "203.0.113.9").status_code == 429      # the guesser is blocked
    assert worker_login(worker, "198.51.100.7", "password123").status_code == 200  # ada isn't
