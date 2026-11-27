# To-do API

A small webapp project for learning FastAPI and various backend related features:
request validation, status codes, a SQLite database, and tests.

## The web page

The page is a React app in [frontend/](frontend/), built with Vite into
`src/static`, which is what gets served at `/`.

## Users and login

Every to-do belongs to a user, and each user only sees and changes their own.
Someone else's to-do returns 404, the same as one that doesn't exist.

1. `POST /auth/register` with a username and password creates an account.
   Passwords are stored as PBKDF2-SHA256 hashes
   ([src/passwords.py](src/passwords.py)).
2. `POST /auth/token` with the same username and password (as form fields)
   returns an **access token**: a signed JWT that expires after a day.
3. Send the token on every to-do request in the header
   `Authorization: Bearer <token>`. The web page does this for you.

Tokens are signed with a secret key, `SECRET_KEY`, which is set as a secret
on the Cloudflare Worker.

### Limits on password guessing

- **Logging in:** after **5 failed logins** for one username from one
  address, or **30** from one address across all usernames, within 15
  minutes, further attempts get **429 Too Many Requests** (with a
  `Retry-After` header). A successful login clears the count. Account
  deletion uses the same limit.
- **Registering:** at most **5 attempts per address per hour**, successful or
  not, then **429**.

Attempts are recorded in the database (the `login_failure` table; see
[src/ratelimit.py](src/ratelimit.py)). On a Worker the visitor's address
comes from Cloudflare's `CF-Connecting-IP` header.

### Deleting an account

On the login screen, **Delete my account…** asks for the username and
password, then calls `POST /auth/delete-account`. This permanently deletes the
account and everything it owns: its to-dos, pins and notices. A wrong username
or password returns **401** and deletes nothing. Afterwards the username can
be registered again.

## The database

The app uses SQLite: a file, `todos.db`, on your computer, and
[D1](https://developers.cloudflare.com/d1/) (Cloudflare's SQLite database) on
a Worker. [src/database.py](src/database.py) picks the right one.

### Tables and migrations

The tables are defined in SQL files in [migrations/](migrations/), applied in
name order.

### Running on Cloudflare Workers

[wrangler.jsonc](wrangler.jsonc) sets up the Worker and gives it the D1
database as `env.DB`. Cloudflare serves the web page straight from
`src/static`; everything else goes to the FastAPI app.

### Previews of other branches

Pushing a branch other than the production one makes Cloudflare build a
**Preview** with its own URL. Previews use a **separate database**,
`todo-webapp-preview`, shared by all previews, and their own `SECRET_KEY`.
[tests/test_wrangler_config.py](tests/test_wrangler_config.py) fails if
previews are pointed at the production database.

## Due dates

A to-do can have an optional date and time, `due_at`. Send it as an ISO
date-time such as `"2026-12-01T09:30:00Z"`; times are stored and returned in
UTC. Send `null` to remove the date.

The web page shows dates in your own time zone, and marks open to-dos that
are past their date as **overdue**.

## Map pins

A to-do can have a pin on a map (a `latitude` and `longitude`). Send both to
pin it, or both as `null` to remove the pin. Sending only one returns **422**.

The map uses [Leaflet](https://leafletjs.com/) and
[OpenStreetMap](https://www.openstreetmap.org/) tiles, so there's no API key
to set up. Click **Pin** on a to-do, then click the map. Drag a marker to move
it, click a marker to see its to-do, or click **Unpin** to remove the pin.
Open to-dos have blue markers and done ones green.

### Public pins

A pinned to-do can be made **public** by setting `is_public` to `true` (the
Private / Public switch on the web page). Everyone who's logged in then sees
it as an orange marker, with its title, description, due date and the
poster's username.

- Only a pinned to-do can be public (otherwise **422**).
- Removing the pin makes it private again.
- `GET /pins/public` returns the **newest 1,000** public pins.

### Limits on to-dos and pins

Each user can have at most:

| What | Limit |
|------|-------|
| To-dos, pinned or not | **100** |
| Pins (public or private) | **20** |
| Public pins | **10** |

Going over one returns **403** with a message saying which limit was hit.
Editing a to-do or pin you already have always works. The numbers are
constants near the top of [src/main.py](src/main.py).

### Admins and moderation

Admins can delete anyone's **public** pin. To make a user an admin (they must
have registered first), run this in the `todo-webapp` folder:

```powershell
python -m src.make_admin alice
```

Add `--remove` to take it away. That changes your local `todos.db`; for the D1
database on Cloudflare, look up the account's id (check it lists exactly one
account), then update that id:

```powershell
npx wrangler d1 execute todo-webapp --remote --command "SELECT id, username FROM user WHERE username = 'alice' COLLATE NOCASE"
```

```powershell
npx wrangler d1 execute todo-webapp --remote --command "UPDATE user SET is_admin = 1 WHERE id = 1"
```

Admins see a **Delete pin** button in other people's public pins. Deleting
asks for a reason and, optionally, a ban (1 day to 1 year). Then:

- The to-do is deleted.
- Its owner sees a popup the next time they open the site, with the reason
  and when any ban ends.
- With a ban, the owner's other public pins are made private and they can't
  make any pin public until the ban ends (**403**).

### Map tiles

[frontend/public/tile-sw.js](frontend/public/tile-sw.js) is a service worker
that caches the tiles you've viewed (for at most 30 days), following the
[OpenStreetMap tile usage policy](https://operations.osmfoundation.org/policies/tiles/).
It only works on `https://` pages or `localhost`. The map needs an internet
connection for places you haven't viewed before.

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
