"""Make a user an admin (or take it away). Run from the todo-webapp folder:

    python -m src.make_admin alice           # alice becomes an admin
    python -m src.make_admin alice --remove  # alice is a normal user again

This changes your local todos.db. For the D1 database on Cloudflare, use
Wrangler instead: look up the account's id (check it lists exactly one
account), then update that id (see "Admins and moderation" in the README):

    npx wrangler d1 execute todo-webapp --remote --command "SELECT id, username FROM user WHERE username = 'alice' COLLATE NOCASE"
    npx wrangler d1 execute todo-webapp --remote --command "UPDATE user SET is_admin = 1 WHERE id = 1"

There's deliberately no API endpoint for this: only someone who can run
commands on the server (you) can create admins.
"""

import argparse
import asyncio
import sqlite3

from src.database import LOCAL_DATABASE, Database, SQLiteDatabase, apply_migrations


async def set_admin(db: Database, username: str, is_admin: bool) -> bool:
    """Returns False if there's no such user. Raises ValueError if the name
    matches more than one account, which only a database from before
    migration 0003 can hold: changing them all, or a random one of them,
    could make the wrong person an admin."""
    users = await db.all("SELECT id, username FROM user WHERE username = ? COLLATE NOCASE", username)
    if not users:
        return False
    if len(users) > 1:
        names = ", ".join(sorted(user["username"] for user in users))
        raise ValueError(f"{username!r} matches more than one account ({names}). Rename all but one first.")
    await db.run("UPDATE user SET is_admin = ? WHERE id = ?", is_admin, users[0]["id"])
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Make a user an admin, or stop them being one.")
    parser.add_argument("username")
    parser.add_argument("--remove", action="store_true", help="take admin rights away instead")
    args = parser.parse_args()

    db = SQLiteDatabase(LOCAL_DATABASE)
    try:
        try:
            apply_migrations(db)  # makes sure the tables exist
        except sqlite3.IntegrityError as error:
            # The only migration that can fail this way is 0003, when two
            # usernames differ only in case.
            raise SystemExit(
                f"Couldn't update todos.db ({error}). Two usernames probably differ only in case: "
                "see the comment at the top of migrations/0003_username_nocase.sql for how to fix that."
            )
        try:
            found = asyncio.run(set_admin(db, args.username, not args.remove))
        except ValueError as error:
            raise SystemExit(str(error))
        if not found:
            raise SystemExit(f"No user called {args.username!r}. They need to register first.")
    finally:
        db.close()
    print(f"{args.username} is {'no longer' if args.remove else 'now'} an admin. "
          "They may need to reload the page to see the change.")


if __name__ == "__main__":
    main()
