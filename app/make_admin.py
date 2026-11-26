"""Make a user an admin (or take it away). Run from the todo-api folder:

    python -m app.make_admin alice           # alice becomes an admin
    python -m app.make_admin alice --remove  # alice is a normal user again

There's deliberately no API endpoint for this: only someone who can run
commands on the server (you) can create admins.
"""

import argparse

from sqlmodel import Session, select

from app.database import create_db_and_tables, engine
from app.models import User


def set_admin(session: Session, username: str, is_admin: bool) -> bool:
    """Returns False if there's no such user."""
    user = session.exec(select(User).where(User.username == username)).first()
    if user is None:
        return False
    user.is_admin = is_admin
    session.add(user)
    session.commit()
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Make a user an admin, or stop them being one.")
    parser.add_argument("username")
    parser.add_argument("--remove", action="store_true", help="take admin rights away instead")
    args = parser.parse_args()

    create_db_and_tables()  # makes sure the is_admin column exists
    with Session(engine) as session:
        if not set_admin(session, args.username, not args.remove):
            raise SystemExit(f"No user called {args.username!r}. They need to register first.")
    print(f"{args.username} is {'no longer' if args.remove else 'now'} an admin. "
          "They may need to reload the page to see the change.")


if __name__ == "__main__":
    main()
