# To-do API

A small webapp project for learning FastAPI and various backend related features:
request validation, status codes, a SQLite database, and tests.

## Project layout

```
todo-webapp/
├── src/
│   ├── main.py      # the FastAPI app and the to-do endpoints
│   ├── auth.py      # user accounts, passwords and login tokens
│   ├── passwords.py # password hashing (PBKDF2 via WebCrypto)
│   ├── moderation.py  # admins removing public pins, notices, bans
│   ├── ratelimit.py   # slows down password guessing
│   ├── make_admin.py  # command to make a user an admin
│   ├── models.py    # SQLModel models (the shape of the data + the tables)
│   ├── database.py  # database connection and session dependency
│   └── static/      # the built web page served at / (made by `npm run build`)
├── frontend/        # the web page's source: a React app built with Vite
│   ├── package.json
│   ├── vite.config.js   # builds into src/static; dev server proxies the API
│   ├── index.html
│   ├── public/
│   │   └── tile-sw.js   # keeps map tiles you've viewed (see "Map tiles")
│   └── src/
│       ├── main.jsx     # starts React, registers the tile cache
│       ├── App.jsx      # login screen or the to-do app
│       ├── api.js       # fetch wrapper: login token, error messages
│       ├── format.js    # dates and small helpers
│       ├── styles.css   # how it looks
│       └── components/  # AuthView, TodoApp, TodoTable, MapPanel, dialogs
├── tests/
│   ├── conftest.py      # the in-memory test database
│   ├── test_todos.py
│   └── test_passwords.py
├── requirements.txt
├── todos.db         # created the first time you run the server
└── README.md
```

## Setup (Windows, PowerShell)

You need Python 3.10 or newer (it's tested with 3.10.6). The packages go in
a virtual environment, `.venv`, so they're kept apart from other Python
projects on your computer. From inside the `todo-webapp` folder:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

If PowerShell blocks the activate script, run this once and try again:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

Activate it (the second line above) in each new terminal before running the
server or the tests; your prompt shows `(.venv)` while it's active.
`requirements.txt` pins the exact versions the project is tested with.

## Run the server

```powershell
fastapi dev src/main.py
```

Then open:

- <http://127.0.0.1:8000> for the web page (see "The web page" below if
  you change it). Create an account, then add, edit, tick off and delete
  your to-dos.
- <http://127.0.0.1:8000/docs> to try every endpoint with "Try it out".
  Register with `POST /auth/register` first, then click **Authorize** at the
  top and log in, so the to-do endpoints know who you are.

## The web page

The page is a React app in [frontend/](frontend/). FastAPI serves the built
copy in `src/static`, which is already there, so you only need Node.js
(<https://nodejs.org>) if you change the page.

```powershell
cd frontend
npm install
```

While working on it, run the FastAPI server as usual and, in a second
terminal, the Vite dev server:

```powershell
npm run dev
```

Open <http://localhost:5173/>. Edits show up instantly, and API calls are
passed through to the FastAPI server on port 8000. When you're done, build it
so FastAPI serves the new version at <http://127.0.0.1:8000>:

```powershell
npm run build
```

The built `index.html` and `tile-sw.js` are sent with `Cache-Control:
no-cache`, so a reload always picks up a new build. The JavaScript and CSS in
`src/static/assets` have a hash of their contents in their names, so they're
cached for a year: a changed file always gets a new name.

## Users and login

Every to-do belongs to a user, and each user only sees and changes their own.
Someone else's to-do returns 404, the same as one that doesn't exist.

1. `POST /auth/register` with a username and password creates an account. Only
   a hash of the password is stored, never the password itself (see
   "Password hashing" below).
2. `POST /auth/token` with the same username and password (as form fields)
   returns an **access token**: a signed JWT that says which user you are and
   expires after a day.
3. Send the token on every to-do request in the header
   `Authorization: Bearer <token>`. The web page does this for you.

Tokens are signed with a secret key. Set the `SECRET_KEY` environment variable
to choose one; otherwise the app makes a random one and saves it in
`.secret_key` (ignored by git). Deleting that file logs everyone out.

To-dos created before accounts existed are given to the **first** user who
registers.

### Password hashing

Passwords are hashed with **PBKDF2-SHA256** (100,000 rounds, a random salt
per password) in [src/passwords.py](src/passwords.py). On Cloudflare Workers
the work is done by the runtime's WebCrypto API (`crypto.subtle`); everywhere
else Python's `hashlib` does the same calculation, so a hash made in one place
can be checked in the other. 100,000 rounds is the most Cloudflare's WebCrypto
allows. It's weaker against guessing than argon2, which WebCrypto doesn't
offer, so long passwords matter more.

Accounts created before this change have argon2 hashes. They can still log in
if the `pwdlib[argon2]` package is installed (`pip install "pwdlib[argon2]"`),
and their hash is switched to PBKDF2 on that login. Without it (on Workers,
for one), those accounts can't log in until they're registered again.

### Limits on password guessing

After **5 failed logins** for one username from one address, or **30 failed
logins** from one address across all usernames, within 15 minutes, further
attempts get **429 Too Many Requests** (with a `Retry-After` header) until
the oldest failures are 15 minutes old. That includes the right password.
A successful login clears the count for that username and address. Account
deletion is guarded by the same limit. The counts live in memory
([src/ratelimit.py](src/ratelimit.py)), so they reset when the server restarts.

### Deleting an account

On the login screen, **Delete my account…** opens a prompt that asks for the
username and password; the button that actually deletes is inside it. This
calls `POST /auth/delete-account` with `{"username": ..., "password": ...}`,
which permanently deletes the account and everything it owns: all its
to-dos, so all its pins (public ones too), and its notices. A wrong username
or password returns **401** and deletes nothing. Afterwards the username can
be registered again.

Each account has a random `token_salt` that's built into its login tokens and
checked on every request. SQLite can give a new account the id of a deleted
one, and this stops the deleted account's old tokens from working for the
new account.

## The database

To-dos are saved in `todos.db` in the `todo-webapp` folder, so they're kept
when you restart the server. Always start the server from this folder, or it
will create a new, empty `todos.db` wherever you are.

- **Start fresh:** stop the server and delete `todos.db`. A new, empty one is
  created on the next start.
- **After changing a table model** (adding a column, say), delete `todos.db`
  too. The app creates missing tables at startup but doesn't change tables
  that already exist. Real projects use migrations (Alembic) to change tables
  without losing data.
- **Look inside:** open `todos.db` with a free viewer such as
  [DB Browser for SQLite](https://sqlitebrowser.org/), or set `echo=True` in
  `src/database.py` to print every SQL query the app runs.

## Due dates

A to-do can have an optional date and time, `due_at`. Send it as an ISO
date-time such as `"2026-12-01T09:30:00Z"`; a time with a zone (`+01:00`) is
converted to UTC, and one without a zone is taken to be UTC already. The API
always sends times back in UTC with a `Z`. Send `null` to remove the date.

The web page shows dates in your own time zone, and marks open to-dos that
are past their date as **overdue**.

## Map pins

A to-do can have a pin on a map (a `latitude` and `longitude`), but it
doesn't have to. Send both to pin it, or both as `null` to remove the pin.
Sending only one of them returns **422**.

The web page shows a map below the list, drawn with
[Leaflet](https://leafletjs.com/) and free
[OpenStreetMap](https://www.openstreetmap.org/) tiles, so there's no API key
or account to set up. Click **Pin** on a to-do, then click the map. Drag a
marker to move it, click a marker to see its to-do, click the pin next to a
title to find it on the map, or click **Unpin** to remove the pin. Open
to-dos have blue markers and done ones have green markers.

### Public pins

A pinned to-do can be made **public** by setting `is_public` to `true` (the 
Private / Public switch next to its pin on the web page). Everyone who's
logged in then sees it on their map as an orange marker, with its title,
description, due date and **the username of whoever posted it**.

- Only a pinned to-do can be public (otherwise **422**).
- Removing the pin makes it private again, so re-pinning it later doesn't
  share it by surprise.
- `GET /pins/public` lists every public pin with its owner's username.

### Admins and moderation

Admins can delete anyone's **public** pin. There's no button or endpoint to
create admins: run this in the `todo-webapp` folder (the user must have
registered first):

```powershell
python -m src.make_admin alice
```

Add `--remove` to take it away again. An admin sees an **Admin** badge next to
their name, and a **Delete pin** button in the popup of other people's
public pins. Deleting asks for a reason and, optionally, a ban (1 day to
1 year). Then:

- The to-do is deleted from the database.
- The next time its owner opens the site, a popup tells them which to-do was
  removed, the admin's reason, and when any ban ends. Once they click **OK**
  it doesn't come back.
- With a ban, the owner's other public pins are made private and they can't
  make any pin public until the ban ends (**403**). Everything else, such as
  their own list and map, works as normal.

### How the page loads data

When you log in, the page fetches your to-dos and everyone's public pins
once and keeps a copy. The All/Open/Done filters, Edit and Cancel redraw from
that copy without asking the server. After you change a to-do, only your
to-dos are fetched again, and your markers are redrawn only if something a
marker shows changed (a pin added, moved or removed, or a pinned to-do's
title, description, date, done state or public setting). In React terms: the
data lives in state in `TodoApp.jsx`, and each marker in `MapPanel.jsx` is a
memoised component that compares only those fields. Other people's
public pins are only fetched again when you click **Refresh** or, for admins,
after deleting one.

### Map tiles

[frontend/public/tile-sw.js](frontend/public/tile-sw.js) is a service worker that keeps
the tiles you've looked at, following the
[OpenStreetMap tile usage policy](https://operations.osmfoundation.org/policies/tiles/):

- It only keeps tiles the map showed you. It never downloads tiles ahead of
  time or for offline use, which the policy forbids.
- It honours the tile server's caching headers. Today those allow a tile to
  be reused for about a day with no request, then shown immediately and
  quietly refreshed for up to 7 more days, then fetched again. Tiles are never
  kept longer than **30 days**, and at most 3,000 are kept.
- Requests keep the browser's normal `Referer` and never send `no-cache`.
  The attribution "© OpenStreetMap contributors" and a "Report a map issue"
  link are shown on the map.

Service workers only run on `https://` pages or `localhost`. Elsewhere the
browser's own cache still applies.

Leaflet is bundled into the page, but the map tiles come from the internet,
so the map needs a connection for places you haven't viewed before.

## Run the tests

```powershell
pytest
```

The tests use a separate in-memory database, so they never change
`todos.db`.

## Endpoints

| Method | Path              | What it does                          | Success code |
|--------|-------------------|---------------------------------------|--------------|
| GET    | `/`               | The web page                          | 200          |
| GET    | `/health`         | Health check                          | 200          |
| POST   | `/auth/register`  | Create an account                     | 201          |
| POST   | `/auth/token`     | Log in, get an access token           | 200          |
| GET    | `/auth/me`        | Who am I, am I an admin, am I banned? | 200          |
| POST   | `/auth/delete-account` | Delete an account and all its data | 204        |
| GET    | `/todos`          | List to-dos, open first (`?done=`, `?limit=`, `?offset=`) | 200 |
| PUT    | `/todos/order`    | Reorder to-dos (`{"ids": [3, 1, 2]}`) | 204          |
| GET    | `/pins/public`    | Everyone's public pins, with usernames | 200         |
| DELETE | `/admin/pins/{id}` | Admins: delete a public pin (`{"reason": "...", "ban_days": 7}`) | 204 |
| GET    | `/notices`        | Your unread notices                   | 200          |
| POST   | `/notices/{id}/dismiss` | Mark a notice as read           | 204          |
| GET    | `/todos/{id}`     | Get one to-do                         | 200          |
| POST   | `/todos`          | Create a to-do                        | 201          |
| PATCH  | `/todos/{id}`     | Update some fields                    | 200          |
| DELETE | `/todos/{id}`     | Delete a to-do                        | 204          |

All the `/todos` endpoints need a login: without a valid token they return
**401**. A missing id (or another user's to-do) returns **404**, a taken
username returns **409**, and invalid input (an empty title, say) returns
**422** with details about what was wrong.