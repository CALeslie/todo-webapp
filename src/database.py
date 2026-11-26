"""Database setup.

SQLite keeps the whole database in a single file, todos.db, which is created
in the folder you start the server from (the todo-api folder).
"""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends
from sqlmodel import Session, SQLModel, create_engine

DATABASE_URL = "sqlite:///todos.db"

# check_same_thread=False is needed for SQLite because FastAPI can handle
# requests on different threads. Set echo=True to print every SQL query
# the app runs, which is a good way to see what SQLModel does for you.
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    echo=False,
)


def create_db_and_tables() -> None:
    """Create any tables that don't exist yet. Existing data is left alone."""
    SQLModel.metadata.create_all(engine)
    add_missing_todo_columns()


def add_missing_todo_columns() -> None:
    """A tiny hand-written migration.

    create_all() makes new tables but never changes existing ones, so an
    older todos.db has a todo table without the columns added later. Add
    them here, keeping the existing rows. (Real projects use a migration
    tool such as Alembic for this.)
    """
    with engine.begin() as conn:
        columns = [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(todo)")]
        if "user_id" not in columns:  # added with user accounts
            conn.exec_driver_sql("ALTER TABLE todo ADD COLUMN user_id INTEGER REFERENCES user (id)")
            conn.exec_driver_sql("CREATE INDEX ix_todo_user_id ON todo (user_id)")
        if "position" not in columns:  # added with reordering
            conn.exec_driver_sql("ALTER TABLE todo ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
            # Keep the order people already had: oldest first.
            conn.exec_driver_sql("UPDATE todo SET position = id")
        if "latitude" not in columns:  # added with map pins
            conn.exec_driver_sql("ALTER TABLE todo ADD COLUMN latitude FLOAT")
            conn.exec_driver_sql("ALTER TABLE todo ADD COLUMN longitude FLOAT")
        if "due_at" not in columns:  # added with due dates
            conn.exec_driver_sql("ALTER TABLE todo ADD COLUMN due_at DATETIME")
        if "is_public" not in columns:  # added with public pins
            conn.exec_driver_sql("ALTER TABLE todo ADD COLUMN is_public BOOLEAN NOT NULL DEFAULT 0")

        user_columns = [row[1] for row in conn.exec_driver_sql("PRAGMA table_info(user)")]
        if "is_admin" not in user_columns:  # added with admins
            conn.exec_driver_sql("ALTER TABLE user ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0")
            conn.exec_driver_sql("ALTER TABLE user ADD COLUMN public_ban_until DATETIME")
        if "token_salt" not in user_columns:  # added with account deletion
            conn.exec_driver_sql("ALTER TABLE user ADD COLUMN token_salt VARCHAR NOT NULL DEFAULT ''")
            # Give every existing user their own random value. (Tokens made
            # before this don't carry one, so everyone logs in again once.)
            conn.exec_driver_sql("UPDATE user SET token_salt = lower(hex(randomblob(8)))")


def get_session() -> Iterator[Session]:
    """Give each request its own database session, closed when it's done.

    Endpoints ask for one with a `session: SessionDep` parameter, and FastAPI
    calls this function for them. This is FastAPI's "dependency injection".
    """
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]
