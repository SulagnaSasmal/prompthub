import os
import secrets
import uuid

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
from app.models.workflow_v2 import Run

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


@pytest.fixture()
def run_id(client, db, sign_in):
    """A run by 'owner' with real model output."""
    headers = {"Authorization": f"Bearer {sign_in('owner', 'author')}"}
    prompt_id = client.post("/api/v1/prompts", headers=headers, json={
        "name": "P", "description": "d", "category": "Documentation", "subcategory": "s",
        "target_model": "m", "risk_level": "Low", "tags": [],
    }).json()["prompt_id"]
    version_id = client.post(f"/api/v1/prompts/{prompt_id}/versions", headers=headers, json={
        "version_number": "1.0", "prompt_text": "Summarize {{source}}", "change_summary": "c",
        "variables": [{"name": "source", "label": "Source"}],
    }).json()["version_id"]
    value = client.post(f"/api/v1/versions/{version_id}/run", headers=headers, json={
        "input_payload": {"source": "s"},
    }).json()["run_id"]
    db.query(Run).filter(Run.run_id == uuid.UUID(value)).update({"model": "real-model", "output_text": "Real"})
    db.commit()
    return value
