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
│   ├── models.py    # SQLModel models: the shape of requests, responses and rows
│   ├── database.py  # SQLite locally, Cloudflare D1 on a Worker; runs migrations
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
├── migrations/      # the tables, as SQL (see "The database")
│   ├── 0001_initial.sql
│   └── 0002_login_failures.sql
├── tests/
│   ├── conftest.py      # the in-memory test database
│   ├── fake_d1.py       # a stand-in for D1, for testing
│   ├── test_database.py
│   ├── test_todos.py
│   ├── test_ratelimit.py
│   ├── test_passwords.py
│   └── test_wrangler_config.py  # previews never use the production database
├── requirements-local.txt  # exact package versions for running locally
├── pyproject.toml   # test settings, and the Worker's package list
├── wrangler.jsonc   # Cloudflare Worker settings: the D1 database
├── wrangler.preview-migrations.jsonc  # only for migrating the preview database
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
pip install -r requirements-local.txt
```

If PowerShell blocks the activate script, run this once and try again:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

Activate it (the second line above) in each new terminal before running the
server or the tests; your prompt shows `(.venv)` while it's active.
`requirements-local.txt` pins the exact versions the project is tested with.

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

Tokens are signed with a secret key. Locally, set the `SECRET_KEY` environment
variable to choose one; otherwise the app makes a random one on the first
request and saves it in `.secret_key` (ignored by git). Deleting that file
logs everyone out.

On a Cloudflare Worker the key must be set as a secret, because every copy of
the Worker has to sign with the same one (and Workers don't allow the app to
make random values while it loads):

```powershell
npx wrangler secret put SECRET_KEY
```

Without it, logging in on the Worker answers 500 with a message saying so.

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
deletion is guarded by the same limit. Attempts refused with 429 aren't
counted, so retrying while blocked doesn't make the block longer.

The limit holds even when many guesses arrive at the same moment. Each
attempt is written down as a failure *before* its (slow) password check, and
only the first 5 (or 30) written get checked; the rest get 429. If the
password was right, the attempt is taken back out.

Failed attempts are stored in the database (the `login_failure` table; see
[src/ratelimit.py](src/ratelimit.py)), not in memory. A Cloudflare Worker
runs as many separate copies that share no memory and can be stopped at any
time, so only the database gives every copy the same count. On a Worker the
visitor's address comes from Cloudflare's `CF-Connecting-IP` header; locally
that header is ignored, because anyone could send it.

**Registering** is limited too: at most **5 attempts per address per hour**
(whether they make an account or not, e.g. a taken username), after which
`POST /auth/register` returns **429** with a `Retry-After` header until the
oldest attempt is an hour old. Each new account costs a slow password hash,
and without a limit a script could make endless accounts, or someone banned
from public pins could just register a new name. The check runs before the
password is hashed, so a blocked attempt costs almost nothing, and like the
login limit it holds when many registrations arrive at once. These
attempts live in the same `login_failure` table (keys starting with
`"register"`); rows are kept for an hour, the longer of the two windows.

An extra layer worth adding: a **rate limiting rule** in the Cloudflare
dashboard (Security → WAF → Rate limiting rules) for paths starting with
`/auth/`. Cloudflare then turns away floods before they reach the Worker at
all, so they don't use up its CPU time. The limits in the app still apply
either way.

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

The app uses SQLite. On your computer that's a file, `todos.db`; on
Cloudflare it's [D1](https://developers.cloudflare.com/d1/), Cloudflare's
database for Workers, which is SQLite underneath. The app sends both the same
SQL through [src/database.py](src/database.py), which picks D1 when the
request comes through a Worker and `todos.db` otherwise. Every query is plain
SQL with `?` placeholders, so values are never pasted into the SQL itself.

Locally, to-dos are saved in `todos.db` in the `todo-webapp` folder, so
they're kept when you restart the server. Always start the server from this
folder, or it will create a new, empty `todos.db` wherever you are.

- **Start fresh:** stop the server and delete `todos.db`. A new, empty one is
  created on the next request.
- **Look inside:** open `todos.db` with a free viewer such as
  [DB Browser for SQLite](https://sqlitebrowser.org/).

### Tables and migrations

The tables are defined in SQL files in [migrations/](migrations/), applied in
name order. Locally the app applies any it hasn't yet the first time it opens
`todos.db`; on Cloudflare you apply them with Wrangler. Both remember which
files have run in a table called `d1_migrations`.

To change a table (add a column, say), add a new numbered file such as
`migrations/0002_add_tags.sql` with the SQL for the change, and never edit a
file that has already been applied. Then:

```powershell
npx wrangler d1 migrations apply todo-webapp --remote
```

### Running on Cloudflare Workers

[wrangler.jsonc](wrangler.jsonc) sets up the Worker and gives it the D1
database as `env.DB`. The database was made with:

```powershell
npx wrangler d1 create todo-webapp
```

and its id is in `wrangler.jsonc`. Apply the migrations (above),
and run the Worker on your computer with a local copy of D1 (this needs
[uv](https://docs.astral.sh/uv/)):

```powershell
uv run pywrangler dev
```

The web page is served by Cloudflare straight from `src/static` (the
`assets` section of `wrangler.jsonc`): a request that matches a file there,
such as `/` or `/assets/...`, never reaches the Worker, and everything else
goes to the FastAPI app. Caching rules for those files are in
[frontend/public/_headers](frontend/public/_headers), which the build copies
into `src/static`. When Cloudflare builds from your repository, the build
command has to install the page's packages first:

```
cd frontend && npm ci && npm run build
```

`SECRET_KEY` must be set as a Worker secret (see "Users and login").

### Previews of other branches

When you push a branch other than the production one, Cloudflare builds a
**Preview** of it (`npx wrangler preview`) with its own URL. Previews don't
share the production Worker's bindings or secrets: they use the `previews`
block in `wrangler.jsonc`, which points `env.DB` at a **separate database**,
`todo-webapp-preview`. Previews must never use the production database
(they'd read and change real users' data);
[tests/test_wrangler_config.py](tests/test_wrangler_config.py) fails if
anyone points them at it.

When a migration is added, apply it to the preview database too. Wrangler
only reads the top-level database in a config file, so
[wrangler.preview-migrations.jsonc](wrangler.preview-migrations.jsonc) exists
just for this:

```powershell
npx wrangler d1 migrations apply PREVIEW_DB --remote --config wrangler.preview-migrations.jsonc
```

Previews need their own `SECRET_KEY`. Use a different value from
production, so a login token from a preview never works on the real site.
This sets it for every Preview created from now on:

```powershell
npx wrangler preview base-config secret put SECRET_KEY
```

A Preview that already exists keeps the secrets it was made with; set one
for it with `npx wrangler preview secret put SECRET_KEY --name <branch>`.

All previews share the one preview database, so test accounts and to-dos
made on one branch's preview show up on the others.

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
- `GET /pins/public` lists public pins with their owners' usernames: the
  **newest 1,000** (by id), oldest first. Older ones are left out of the
  reply, and nothing on the page says so. "Newest" means the to-do was
  *created* most recently: an old to-do made public today still counts as
  old. A later step could be to send only the pins inside the part of the
  map you're looking at (a "bounding box"), so far more pins could exist
  without making the reply bigger.

### Limits on to-dos and pins

So that one account can't make every user's page slow (or the server go
past Cloudflare's free-plan limit of about 10 ms of CPU time per request),
each user can have at most:

| What | Limit | Counted when |
|------|-------|--------------|
| To-dos, pinned or not | **100** | creating a to-do |
| Pins (to-dos with a location, public or private) | **20** | creating a pinned to-do, or adding a location to one |
| Public pins | **10** | creating a public pin, or making a pin public |

Going over one is a **403**, with a message saying which limit and what to
do, e.g. "You can have at most 20 pins at a time. Remove a location from one
to add another." The web page shows it in the red status line. Moving,
renaming or ticking off a pin you already have always works, even at the
limit. The numbers are constants near the top of
[src/main.py](src/main.py).

The page lists your to-dos with `GET /todos?limit=1000`. Since you can't have
more than 100, that always gets all of them.

### Admins and moderation

Admins can delete anyone's **public** pin. There's no button or endpoint to
create admins: run this in the `todo-webapp` folder (the user must have
registered first):

```powershell
python -m src.make_admin alice
```

Add `--remove` to take it away again. That changes your local `todos.db`; for
the D1 database on Cloudflare, run:

```powershell
npx wrangler d1 execute todo-webapp --remote --command "UPDATE user SET is_admin = 1 WHERE username = 'alice'"
```

An admin sees an **Admin** badge next to their name, and a **Delete pin** button in the popup of other people's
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
`todos.db`. The D1 code is tested against a stand-in for D1
([tests/fake_d1.py](tests/fake_d1.py)); `uv run pywrangler dev` is how to try
the real thing.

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
| GET    | `/pins/public`    | The newest 1,000 public pins, with usernames | 200   |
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