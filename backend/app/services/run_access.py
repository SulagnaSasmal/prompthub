from fastapi import HTTPException

from app.core.permissions import parse_roles
from app.models.user import User
from app.models.workflow_v2 import Run


def check_run_access(run: Run, user: User, action: str) -> None:
    """People use their own runs. Reviewers and approvers can use any run."""
    if run.run_by != user.user_id and not parse_roles(user.roles) & {"reviewer", "approver"}:
        raise HTTPException(status_code=403, detail=f"You can only {action} your own runs")
