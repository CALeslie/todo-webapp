"""Fixtures shared by every test file. pytest finds this file by its name."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from src.database import get_session
from src.main import app
from src.ratelimit import login_limiter


@pytest.fixture
def anon():
    """A client that is not logged in, with its own empty database."""
    # "sqlite://" with no file name means an in-memory database.
    # StaticPool makes every connection share that one database.
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    def get_test_session():
        with Session(engine) as session:
            yield session

    # Swap the real database dependency for the test one.
    app.dependency_overrides[get_session] = get_test_session
    login_limiter.reset()  # each test starts with no failed logins remembered
    yield TestClient(app)
    app.dependency_overrides.clear()
    login_limiter.reset()
