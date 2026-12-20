import os
import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("DATABASE_URL", "sqlite:///./test.db")
os.environ["SECRET_KEY"] = secrets.token_urlsafe(48)

from app.core import rate_limit
from app.core.database import Base, get_db
from app.main import app
from app.models.user import User

SQLALCHEMY_TEST_URL = "sqlite:///./test.db"
engine = create_engine(SQLALCHEMY_TEST_URL, connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(scope="function")
def db():
    Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture(scope="function")
def client(db):
    rate_limit.reset()

    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def sign_in(client, db):
    """Creates an account, gives it roles the way an administrator would, and returns its token."""
    def _sign_in(username="testuser", roles="author,reviewer,approver"):
        client.post("/api/v1/auth/register", json={
            "username": username, "email": f"{username}@test.com", "password": "testpass123",
        })
        db.query(User).filter(User.username == username).update({"roles": roles})
        db.commit()
        resp = client.post("/api/v1/auth/login", json={"username": username, "password": "testpass123"})
        return resp.json()["access_token"]
    return _sign_in
