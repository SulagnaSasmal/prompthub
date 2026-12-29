"""People act on their own runs. Reviewers and approvers can act on any run."""
import uuid

import pytest

from app.models.workflow_v2 import Comment, Example, RunRating


def actions(run_id):
    comment = {"target_type": "run", "target_id": run_id}
    return {
        "example": ("POST", f"/runs/{run_id}/promote-example", {"json": {"note": "n"}}),
        "rating": ("POST", f"/runs/{run_id}/rating", {"json": {"tags": ["Useful"]}}),
        "comment": ("POST", "/comments", {"json": {**comment, "body": "b"}}),
        "read comments": ("GET", "/comments", {"params": comment}),
        "export": ("POST", f"/runs/{run_id}/export", {}),
        "compare": ("GET", f"/runs/compare/{run_id}/{run_id}", {}),
    }


ACTIONS = list(actions(""))


@pytest.fixture()
def act(client):
    def _act(username, action, run_id):
        token = client.post("/api/v1/auth/login", json={"username": username, "password": "testpass123"}).json()["access_token"]
        method, path, kwargs = actions(run_id)[action]
        return client.request(method, f"/api/v1{path}", headers={"Authorization": f"Bearer {token}"}, **kwargs)
    return _act


@pytest.mark.parametrize("action", ACTIONS)
def test_authors_cannot_use_other_peoples_runs(db, sign_in, act, run_id, action):
    sign_in("other", "author")
    resp = act("other", action, run_id)
    assert resp.status_code == 403
    assert resp.json()["detail"].endswith("your own runs")
    assert [db.query(model).count() for model in (Comment, Example, RunRating)] == [0, 0, 0]


@pytest.mark.parametrize("action", ACTIONS)
def test_owners_reviewers_and_approvers_can(sign_in, act, run_id, action):
    sign_in("rev", "reviewer")
    sign_in("app", "approver")
    assert all(act(name, action, run_id).status_code in {200, 201} for name in ("owner", "rev", "app"))


@pytest.mark.parametrize("action", ["comment", "read comments"])
def test_comments_need_a_run_that_exists(act, run_id, action):
    assert act("owner", action, str(uuid.uuid4())).status_code == 404
