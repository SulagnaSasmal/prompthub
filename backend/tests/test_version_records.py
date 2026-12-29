"""Versions are saved with their variables, and their evidence locks once they are approved."""
import uuid

import pytest

from app.models.version import Version

VARIABLE = {"name": "source_text", "label": "Source text"}


@pytest.fixture()
def api(client, sign_in):
    headers = {"Authorization": f"Bearer {sign_in()}"}

    def _call(method, path, body=None):
        return client.request(method, f"/api/v1{path}", headers=headers, json=body)
    return _call


@pytest.fixture()
def new_version(api):
    prompt_id = api("POST", "/prompts", {
        "name": f"Prompt {uuid.uuid4()}", "description": "d", "category": "Documentation", "subcategory": "s",
        "target_model": "m", "risk_level": "Low", "tags": [],
    }).json()["prompt_id"]

    def _new(number="1.0", text="Summarize {{source_text}}", variables=(VARIABLE,)):
        return api("POST", f"/prompts/{prompt_id}/versions", {
            "version_number": number, "prompt_text": text, "change_summary": "c", "variables": list(variables),
        })
    _new.prompt_id = prompt_id
    return _new


def test_version_and_variables_are_saved_together(api, new_version):
    resp = new_version()
    assert resp.status_code == 201
    saved = api("GET", f"/versions/{resp.json()['version_id']}/variables").json()
    assert [(v["name"], v["label"], v["required"]) for v in saved] == [("source_text", "Source text", True)]


@pytest.mark.parametrize("variables", [
    [], [VARIABLE, {"name": "extra", "label": "Extra"}], [{**VARIABLE, "var_type": "number"}],
])
def test_wrong_variables_save_nothing(api, new_version, variables):
    assert new_version(variables=variables).status_code == 400
    assert api("GET", f"/prompts/{new_version.prompt_id}/versions").json() == []


@pytest.mark.parametrize("status", ["Draft", "In Review", "Testing", "Approved", "Production", "Retired"])
def test_evidence_locks_after_approval(api, db, new_version, status):
    version_id = new_version().json()["version_id"]
    case = {"name": "n", "input": "i", "expected_behavior": "e"}
    case_id = api("POST", f"/versions/{version_id}/tests", case).json()["test_case_id"]
    db.query(Version).filter(Version.version_id == uuid.UUID(version_id)).update({"status": status})
    db.commit()

    codes = [
        api("POST", f"/versions/{version_id}/tests", case).status_code,
        api("PATCH", f"/tests/{case_id}", {"result": "Fail"}).status_code,
        api("POST", f"/versions/{version_id}/governance-checks", {"check_type": "PII", "result": "Pass"}).status_code,
        api("POST", f"/versions/{version_id}/variables", [VARIABLE]).status_code,
    ]
    locked = status in ("Approved", "Production", "Retired")
    assert codes == ([400] * 4 if locked else [201, 200, 201, 201])
    result = api("GET", f"/versions/{version_id}/tests").json()
    assert next(t for t in result if t["test_case_id"] == case_id)["result"] == ("Not Run" if locked else "Fail")
