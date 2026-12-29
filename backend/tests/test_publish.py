"""Publishing a run: who may do it, and what counts as posted to GitHub."""
import uuid

import httpx
import pytest

from app.core.config import settings
from app.models.user import User
from app.models.workflow_v2 import Run
from app.models.workflow_v3 import ExportEvent
from app.routers import workflow_v3

PULL_REQUEST = "https://github.com/owner/repo/pull/7"
REAL_CLIENT = httpx.Client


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


@pytest.fixture()
def publish(client, db, run_id):
    def _publish(username="owner", target=None):
        token = client.post("/api/v1/auth/login", json={"username": username, "password": "testpass123"}).json()["access_token"]
        body = {"target_type": "github_pr_comment" if target else "downloadable_run_package", "target_reference": target}
        return client.post(f"/api/v1/runs/{run_id}/publish", headers={"Authorization": f"Bearer {token}"}, json=body)
    return _publish


@pytest.fixture()
def github(monkeypatch):
    """Connects GitHub, and returns the requests it receives."""
    requests = []

    def _connect(respond):
        def handle(request):
            requests.append(request)
            return respond(request)
        monkeypatch.setattr(settings, "github_token", "server-token")
        monkeypatch.setattr(workflow_v3.httpx, "Client", lambda **kwargs: REAL_CLIENT(transport=httpx.MockTransport(handle)))
        return requests
    return _connect


@pytest.mark.parametrize(("roles", "expected"), [("author", 403), ("author,reviewer", 201), ("approver", 201)])
def test_only_reviewers_and_approvers_publish_other_peoples_runs(db, sign_in, publish, roles, expected):
    sign_in("other", roles)
    assert publish("other").status_code == expected
    assert db.query(ExportEvent).count() == (1 if expected == 201 else 0)


def test_authors_publish_their_own_runs(db, publish):
    assert db.query(User).filter(User.username == "owner").one().roles == "author"
    assert publish().json()["status"] == "Drafted"


def test_nothing_is_published_when_github_is_not_connected(db, monkeypatch, publish):
    monkeypatch.setattr(settings, "github_token", None)
    resp = publish(target=PULL_REQUEST)
    assert resp.status_code == 400
    assert resp.json()["detail"].startswith("Not posted: GitHub isn't connected")
    assert db.query(ExportEvent).count() == 0


@pytest.mark.parametrize("token", [None, "server-token"])
@pytest.mark.parametrize("target", ["not-a-link", "https://example.com/o/r/pull/1", "https://github.com/o/r/issues/1", "https://[bad"])
def test_only_pull_request_links_are_accepted(db, monkeypatch, publish, token, target):
    monkeypatch.setattr(settings, "github_token", token)
    resp = publish(target=target)
    assert resp.status_code == 400
    assert "GitHub pull request link" in resp.json()["detail"]
    assert db.query(ExportEvent).count() == 0


def test_comment_is_posted_to_the_pull_request(publish, github):
    requests = github(lambda request: httpx.Response(201, json={"html_url": PULL_REQUEST + "#comment"}))
    resp = publish(target=PULL_REQUEST)
    assert (resp.status_code, resp.json()["status"]) == (201, "Published")
    assert resp.json()["target_reference"] == PULL_REQUEST + "#comment"
    assert [str(request.url) for request in requests] == ["https://api.github.com/repos/owner/repo/issues/7/comments"]


def unreachable(request):
    raise httpx.ConnectError("down")


@pytest.mark.parametrize(("respond", "message"), [
    (lambda request: httpx.Response(403), "Not posted: GitHub refused"), (unreachable, "GitHub didn't answer"),
])
def test_a_refused_comment_is_not_recorded_as_published(db, publish, github, respond, message):
    github(respond)
    resp = publish(target=PULL_REQUEST)
    assert resp.status_code == 502
    assert resp.json()["detail"].startswith(message)
    assert db.query(ExportEvent).count() == 0
