"""Approval follows the documented pass marks and governance checks, and the dashboard counts only real rejections."""
import uuid

import pytest
from fastapi import HTTPException

from app.models.evaluation import Evaluation
from app.models.governance import CHECK_TYPES, GovernanceCheck
from app.models.prompt import Prompt
from app.models.test_case import TestCase
from app.models.user import User
from app.models.version import Version
from app.models.workflow_log import WorkflowLog
from app.models.workflow_v2 import Example
from app.services import workflow


@pytest.fixture()
def make_version(db):
    def _make(risk, score, runs=3, checks=CHECK_TYPES):
        author, other = uuid.uuid4(), uuid.uuid4()
        prompt = Prompt(
            name=f"Prompt {uuid.uuid4()}", description="d", category="Documentation", subcategory="s",
            owner_id=author, target_model="m", risk_level=risk, created_by=author, status="Testing",
        )
        db.add(prompt)
        db.flush()
        version = Version(
            prompt_id=prompt.prompt_id, version_number="1.0", prompt_text="Hello",
            change_summary="First", created_by=author, status="Testing",
        )
        db.add(version)
        db.flush()
        db.add(Example(version_id=version.version_id, output_text="o"))
        for i in range(5):
            db.add(TestCase(
                version_id=version.version_id, name=f"adversarial {i}", input="i", expected_behavior="e", result="Pass",
            ))
        for run in range(runs):
            db.add(Evaluation(
                version_id=version.version_id, run_number=run + 1, accuracy_score=8, completeness_score=8, tone_score=8,
                hallucination_score=8, formatting_score=8, overall_score=score, evaluated_by=other,
            ))
        for check_type in checks:
            db.add(GovernanceCheck(
                version_id=version.version_id, check_type=check_type, result="Pass", checked_by=other,
            ))
        db.commit()
        return version
    return _make


def approve(db, version, comment=None, roles=("approver",)):
    return workflow.transition(version, "Approved", uuid.uuid4(), set(roles), comment, db)


@pytest.mark.parametrize(("risk", "score"), [("Low", 85), ("Medium", 85), ("High", 90)])
def test_pass_mark_is_enough(db, make_version, risk, score):
    assert approve(db, make_version(risk, score)).status == "Approved"


@pytest.mark.parametrize(("risk", "score"), [("Medium", 84.9), ("Medium", 70), ("High", 89.9), ("High", 75)])
def test_below_pass_mark_is_refused_even_with_a_reason(db, make_version, risk, score):
    version = make_version(risk, score)
    with pytest.raises(HTTPException) as refused:
        approve(db, version, "Please")
    assert "evaluation_errors" in refused.value.detail
    assert version.status == "Testing"


@pytest.mark.parametrize("comment", [None, "", "   "])
def test_low_risk_needs_a_reason(db, make_version, comment):
    with pytest.raises(HTTPException):
        approve(db, make_version("Low", 75), comment)


def test_low_risk_with_a_reason_is_approved_and_logged(db, make_version):
    version = approve(db, make_version("Low", 75), "Internal use only")
    assert version.status == "Approved"
    assert db.query(WorkflowLog).filter_by(version_id=version.version_id).one().comment == "Internal use only"


def test_only_an_approver_can_accept_a_low_score(db, make_version):
    with pytest.raises(HTTPException):
        approve(db, make_version("Low", 75), "Fine", roles=("reviewer",))


def test_too_few_evaluations_are_refused(db, make_version):
    with pytest.raises(HTTPException):
        approve(db, make_version("Low", 95, runs=2))


@pytest.mark.parametrize("missing", CHECK_TYPES)
def test_every_governance_check_must_be_recorded(db, make_version, missing):
    version = make_version("Medium", 95, checks=[c for c in CHECK_TYPES if c != missing])
    with pytest.raises(HTTPException) as refused:
        approve(db, version)
    assert refused.value.detail == {"governance_errors": [f"Governance checks not recorded: {missing}"]}
    assert version.status == "Testing"


def test_very_low_score_returns_to_draft_and_counts_as_failed(client, db, sign_in, make_version):
    headers = {"Authorization": f"Bearer {sign_in()}"}

    def failed():
        return client.get("/api/v1/dashboard/metrics", headers=headers).json()["failed_prompts_last_90_days"]

    version = make_version("Low", 69.9)
    user = db.query(User).first()
    db.add(WorkflowLog(version_id=version.version_id, from_status=None, to_status="Draft", actor_id=user.user_id))
    db.commit()
    assert failed() == 0  # creating a version is not a failure

    resp = client.post(
        f"/api/v1/versions/{version.version_id}/transition", headers=headers, json={"to_status": "Approved"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "Draft"
    assert failed() == 1


def test_review_queue_says_when_a_reason_is_needed(client, sign_in, make_version):
    low, high = make_version("Low", 75), make_version("High", 87)
    items = client.get("/api/v1/review-queue", headers={"Authorization": f"Bearer {sign_in()}"}).json()
    by_id = {item["version_id"]: item for item in items}
    assert by_id[str(low.version_id)]["approval_reason_required"] is True
    assert by_id[str(high.version_id)]["approval_reason_required"] is False
    assert by_id[str(low.version_id)]["primary_action"] == "Approve"
    assert "Formal quality threshold" in by_id[str(high.version_id)]["missing_requirements"]
