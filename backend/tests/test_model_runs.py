"""Runs say whether an AI model produced them, and only real output can support an approval."""
import uuid

import httpx
import pytest

from app.models.workflow_v2 import Run
from app.routers import workflow_v3
from app.services import model_gateway


@pytest.fixture()
def api(client, sign_in):
    headers = {"Authorization": f"Bearer {sign_in(roles='admin,author,reviewer,approver')}"}

    def _call(method, path, body=None):
        return client.request(method, f"/api/v1{path}", headers=headers, json=body)
    return _call


@pytest.fixture()
def version_id(api):
    prompt_id = api("POST", "/prompts", {
        "name": "P", "description": "d", "category": "Documentation", "subcategory": "s",
        "target_model": "intended-model", "risk_level": "Low", "tags": [],
    }).json()["prompt_id"]
    return api("POST", f"/prompts/{prompt_id}/versions", {
        "version_number": "1.0", "prompt_text": "Summarize {{source}}", "change_summary": "c",
        "variables": [{"name": "source", "label": "Source"}],
    }).json()["version_id"]


@pytest.fixture()
def connect(api, monkeypatch):
    def _connect(call, provider_type="internal_http"):
        monkeypatch.setitem(model_gateway.PROVIDER_CALLS, "internal_http", call)
        resp = api("POST", "/model-providers", {
            "name": "Test", "provider_type": provider_type, "model_name": "connected-model", "status": "Active",
            "config_json": {"endpoint": "https://example.com/model"},
        })
        assert resp.status_code == 201
    return _connect


def run(api, version_id):
    resp = api("POST", f"/versions/{version_id}/run", {"input_payload": {"source": "Faster exports"}})
    assert resp.status_code == 200
    return resp.json()


def promote(api, run_id):
    return [api("POST", f"/runs/{run_id}/promote-{kind}", {"note": "n"}).status_code for kind in ("example", "test")]


@pytest.fixture()
def comments(monkeypatch):
    """GitHub comments that would have been posted."""
    posted = []
    monkeypatch.setattr(workflow_v3, "_publish_github_pr_comment", lambda url, text: posted.append(text) or url)
    return posted


def publish(api, run_id):
    return [api("POST", f"/runs/{run_id}/publish", body) for body in (
        {"target_type": "downloadable_run_package", "mode": "draft"},
        {"target_type": "github_pr_comment", "target_reference": "https://github.com/o/r/pull/1", "mode": "publish"},
    )]


def test_sample_output_cannot_be_published(api, version_id, comments):
    responses = publish(api, run(api, version_id)["run_id"])
    assert [resp.status_code for resp in responses] == [400, 400]
    assert "Sample output can't be published" in responses[0].json()["detail"]
    assert comments == []
    assert api("GET", "/export-events").json() == []


def test_real_output_can_be_published(api, version_id, connect, comments):
    connect(lambda *args: "Real")
    responses = publish(api, run(api, version_id)["run_id"])
    assert [(resp.status_code, resp.json()["status"]) for resp in responses] == [(201, "Drafted"), (201, "Published")]
    assert comments == ["Real"]


def test_without_a_model_the_output_is_a_labeled_sample(api, version_id):
    result = run(api, version_id)
    assert result["is_sample"] is True
    assert result["output_text"].startswith("Sample output: no AI model is connected")
    assert "intended-model" not in result["output_text"] + result["model"]
    assert promote(api, result["run_id"]) == [400, 400]
    assert api("GET", f"/versions/{version_id}/examples").json() == []
    assert api("GET", f"/versions/{version_id}/tests").json() == []


def test_sample_output_from_before_labels_is_still_recognised(api, db, version_id):
    run_id = run(api, version_id)["run_id"]
    db.query(Run).filter(Run.run_id == uuid.UUID(run_id)).update({
        "model": "GPT-5", "output_text": "Generated through PromptHub model gateway using approved model GPT-5.",
    })
    db.commit()
    assert promote(api, run_id) == [400, 400]
    assert [resp.status_code for resp in publish(api, run_id)] == [400, 400]


def test_connected_model_output_is_real(api, version_id, connect):
    connect(lambda config, key, prompt, model: f"Real: {prompt}")
    result = run(api, version_id)
    assert (result["is_sample"], result["model"], result["output_text"]) == (
        False, "connected-model", "Real: Summarize Faster exports",
    )
    assert promote(api, result["run_id"]) == [201, 201]


def fail(*args):
    raise httpx.ConnectError("down")


@pytest.mark.parametrize(("call", "provider_type"), [
    (fail, "internal_http"), (lambda *args: "", "internal_http"), (fail, "aws_bedrock"),
])
def test_failed_model_gives_no_output(api, version_id, connect, call, provider_type):
    connect(call, provider_type)
    result = run(api, version_id)
    assert (result["governance_result"], result["output_text"], result["is_sample"]) == ("Failed", None, False)
    assert "so there is no result" in result["blocked_reason"]
    assert promote(api, result["run_id"]) == [404, 404]


def test_example_can_be_written_by_hand(api, version_id):
    resp = api("POST", f"/versions/{version_id}/examples", {"input_payload": {"source": "s"}, "output_text": "Good"})
    assert resp.status_code == 201
    assert resp.json()["source_run_id"] is None
