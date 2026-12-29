from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.governance import CHECK_TYPES
from app.models.version import Version
from app.models.workflow_log import WorkflowLog
from app.services.audit_service import record_audit_event
from app.services.model_gateway import referenced_variables

# Valid transitions: current_status -> allowed next statuses
TRANSITIONS = {
    "Draft": ["In Review"],
    "In Review": ["Testing", "Draft"],
    "Testing": ["Approved", "In Review"],
    "Approved": ["Production", "Testing"],
    "Production": ["Retired"],
    "Retired": [],
}

# Who can trigger each transition
TRANSITION_ROLES = {
    ("Draft", "In Review"): {"author", "reviewer", "approver"},
    ("In Review", "Testing"): {"reviewer", "approver"},
    ("In Review", "Draft"): {"reviewer", "approver"},
    ("Testing", "Approved"): {"reviewer", "approver"},
    ("Testing", "In Review"): {"reviewer", "approver"},
    ("Approved", "Production"): {"approver"},
    ("Approved", "Testing"): {"approver"},
    ("Production", "Retired"): {"approver"},
}

# Evaluation scores, in percent
MIN_EVALUATIONS = 3
PASS_MARK = 85.0
HIGH_RISK_PASS_MARK = 90.0
REJECT_BELOW = 70.0

# A version's evidence can't change in these states. An Approver can return an Approved version to Testing.
LOCKED_STATUSES = {"Approved", "Production", "Retired"}

VARIABLE_TYPES = ("text", "long-text", "select", "source-reference")

METADATA_REQUIRED = {"name", "description", "category", "subcategory", "target_model"}


def require_open(version: Version) -> None:
    if version.status in LOCKED_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"This version is {version.status}, so its record can't change. Create a new version instead",
        )


def validate_variables(prompt_text: str, variables: list) -> None:
    """The declared variables must be valid and match the {{names}} in the prompt text."""
    if any(v.var_type not in VARIABLE_TYPES for v in variables):
        raise HTTPException(status_code=400, detail=f"var_type must be one of {', '.join(VARIABLE_TYPES)}")
    declared = {v.name for v in variables}
    referenced = referenced_variables(prompt_text)
    detail = {}
    if referenced - declared:
        detail["undeclared_variables"] = sorted(referenced - declared)
    if declared - referenced:
        detail["unused_variables"] = sorted(declared - referenced)
    if detail:
        raise HTTPException(status_code=400, detail=detail)


def _check_metadata(version: Version) -> list[str]:
    prompt = version.prompt
    missing = []
    for field in METADATA_REQUIRED:
        if not getattr(prompt, field, None):
            missing.append(field)
    if not version.change_summary:
        missing.append("change_summary")
    return missing


def _check_test_cases(version: Version) -> list[str]:
    errors = []
    cases = version.test_cases
    required_min = 5 if version.prompt.risk_level == "High" else 3
    if len(cases) < required_min:
        errors.append(f"Minimum {required_min} test cases required (have {len(cases)})")
    if version.prompt.risk_level == "High":
        # Check at least one adversarial case (name must contain "adversarial" or tag it)
        adversarial = [c for c in cases if "adversarial" in c.name.lower()]
        if not adversarial:
            errors.append("High risk prompts require at least one adversarial test case")
    failed = [c for c in cases if c.result == "Fail"]
    if failed:
        errors.append(f"{len(failed)} test case(s) failed — fix before advancing")
    not_run = [c for c in cases if c.result == "Not Run"]
    if not_run:
        errors.append(f"{len(not_run)} test case(s) not yet executed")
    return errors


def pass_mark(risk_level: str) -> float:
    return HIGH_RISK_PASS_MARK if risk_level == "High" else PASS_MARK


def mean_score(version: Version) -> float | None:
    """The version's recorded score, or None until it has enough evaluation runs."""
    evals = version.evaluations
    if len(evals) < MIN_EVALUATIONS:
        return None
    return sum(float(e.overall_score) for e in evals) / len(evals)


def needs_approval_reason(version: Version) -> bool:
    """Low risk versions just under the pass mark can be approved, but only with a written reason."""
    score = mean_score(version)
    return score is not None and version.prompt.risk_level == "Low" and REJECT_BELOW <= score < PASS_MARK


def _check_evaluation(version: Version, actor_roles: set, comment: str | None) -> list[str]:
    score = mean_score(version)
    if score is None:
        return [f"Minimum {MIN_EVALUATIONS} evaluation runs required (have {len(version.evaluations)})"]
    if needs_approval_reason(version):
        if "approver" not in actor_roles:
            return [f"Mean evaluation score {score:.1f}% is below {PASS_MARK:.0f}%, so only an Approver can approve it"]
        if not (comment or "").strip():
            return [f"Mean evaluation score {score:.1f}% is below {PASS_MARK:.0f}%. Give a reason for approving it"]
        return []
    required = pass_mark(version.prompt.risk_level)
    if score < required:
        return [f"Mean evaluation score {score:.1f}% is below the {required:.0f}% needed for {version.prompt.risk_level} risk"]
    return []


def missing_governance_checks(version: Version) -> list[str]:
    recorded = {c.check_type for c in version.governance_checks}
    return [check_type for check_type in CHECK_TYPES if check_type not in recorded]


def _check_governance(version: Version) -> list[str]:
    errors = []
    pii_fails = [c for c in version.governance_checks if c.check_type == "PII" and c.result == "Fail"]
    if pii_fails:
        errors.append("PII governance check has Fail status — hard block on promotion")
    compliance_fails = [
        c for c in version.governance_checks
        if c.check_type == "Compliance" and c.result == "Fail"
        and version.prompt.risk_level == "High"
    ]
    if compliance_fails:
        errors.append("Compliance check failed — hard block for High risk prompts")
    return errors


def _check_runnable_contract(version: Version) -> list[str]:
    errors = []
    declared = {v.name for v in version.variables}
    referenced = referenced_variables(version.prompt_text)
    undeclared = sorted(referenced - declared)
    unused = sorted(declared - referenced)
    if undeclared:
        errors.append(f"Prompt references undeclared variable(s): {', '.join(undeclared)}")
    if unused:
        errors.append(f"Declared variable(s) not used in prompt text: {', '.join(unused)}")
    if not version.examples:
        errors.append("At least one good input/output example is required before approval")
    return errors


def transition(
    version: Version,
    to_status: str,
    actor_id: UUID,
    actor_roles: set,
    comment: str | None,
    db: Session,
) -> Version:
    from_status = version.status
    previous_production_version = None

    if to_status not in TRANSITIONS.get(from_status, []):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot transition from {from_status!r} to {to_status!r}",
        )

    allowed_roles = TRANSITION_ROLES.get((from_status, to_status), set())
    if not actor_roles.intersection(allowed_roles):
        raise HTTPException(status_code=403, detail=f"Role(s) required: {allowed_roles}")

    # Separation of duties: author cannot be sole reviewer/approver
    if to_status in ("Testing", "Production") and str(version.created_by) == str(actor_id):
        raise HTTPException(
            status_code=403,
            detail="Separation of duties: the version author cannot approve their own version",
        )

    # Pre-transition checks
    if to_status == "In Review":
        missing = _check_metadata(version)
        if missing:
            raise HTTPException(status_code=400, detail=f"Missing required fields: {missing}")

    if to_status == "Approved":
        runnable_errors = _check_runnable_contract(version)
        if runnable_errors:
            raise HTTPException(status_code=400, detail={"runnable_errors": runnable_errors})
        test_errors = _check_test_cases(version)
        if test_errors:
            raise HTTPException(status_code=400, detail={"test_errors": test_errors})
        score = mean_score(version)
        if score is not None and score < REJECT_BELOW:
            # The request was to approve, but a score this low sends the version back to its author.
            to_status = "Draft"
            comment = f"Rejected automatically: mean evaluation score {score:.1f}% is below {REJECT_BELOW:.0f}%"
        else:
            eval_errors = _check_evaluation(version, actor_roles, comment)
            if eval_errors:
                raise HTTPException(status_code=400, detail={"evaluation_errors": eval_errors})
            missing_checks = missing_governance_checks(version)
            if missing_checks:
                raise HTTPException(
                    status_code=400,
                    detail={"governance_errors": [f"Governance checks not recorded: {', '.join(missing_checks)}"]},
                )

    if to_status == "Production":
        gov_errors = _check_governance(version)
        if gov_errors:
            raise HTTPException(status_code=400, detail={"governance_errors": gov_errors})
        # Auto-retire previous Production version
        from app.models.prompt import Prompt
        prompt = db.query(Prompt).filter(Prompt.prompt_id == version.prompt_id).first()
        prev_prod = (
            db.query(Version)
            .filter(
                Version.prompt_id == version.prompt_id,
                Version.status == "Production",
                Version.version_id != version.version_id,
            )
            .first()
        )
        if prev_prod:
            previous_production_version = prev_prod
            _log(prev_prod, "Production", "Retired", actor_id, "Auto-retired on promotion of successor", db)
            prev_prod.status = "Retired"
        prompt.current_version = version.version_number
        prompt.status = "Production"

    if to_status == "In Review" and version.submitted_at is None:
        version.submitted_at = datetime.now(UTC)

    _log(version, from_status, to_status, actor_id, comment, db)
    record_audit_event(
        db,
        event_type="workflow.transitioned",
        target_type="version",
        target_id=version.version_id,
        actor_id=actor_id,
        payload={"from_status": from_status, "to_status": to_status, "comment": comment},
    )
    version.status = to_status

    # Sync prompt status to highest-priority version status
    _sync_prompt_status(version, db)

    db.commit()
    db.refresh(version)
    if to_status == "Production":
        from app.services.webhook_delivery import enqueue_deployment_webhooks

        enqueue_deployment_webhooks(db, version, actor_id, previous_production_version)
    return version


def _log(version: Version, from_status: str, to_status: str, actor_id: UUID, comment: str | None, db: Session):
    log = WorkflowLog(
        version_id=version.version_id,
        from_status=from_status,
        to_status=to_status,
        actor_id=actor_id,
        comment=comment,
    )
    db.add(log)


def _sync_prompt_status(version: Version, db: Session):
    from app.models.prompt import Prompt
    prompt = db.query(Prompt).filter(Prompt.prompt_id == version.prompt_id).first()
    if not prompt or version.status == "Production":
        return
    priority = ["Production", "Approved", "Testing", "In Review", "Draft", "Retired"]
    all_versions = prompt.versions
    for p in priority:
        if any(v.status == p for v in all_versions):
            prompt.status = p
            break
