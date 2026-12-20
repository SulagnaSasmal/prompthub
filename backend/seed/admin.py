"""Creates an administrator, or gives an existing account a new password and all roles.

Usage: python -m seed.admin <username> <email>
The password is asked for, or read from ADMIN_PASSWORD.
"""

import getpass
import os
import sys

from pydantic import ValidationError

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.main import app as _app  # noqa: F401  (creates the tables)
from app.models.user import User
from app.schemas.user import UserCreate

ALL_ROLES = "admin,approver,author,reviewer"


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    password = os.getenv("ADMIN_PASSWORD") or getpass.getpass("Password: ")
    try:
        details = UserCreate(username=sys.argv[1], email=sys.argv[2], password=password)
    except ValidationError as exc:
        for error in exc.errors():
            print(f"{error['loc'][0]}: {error['msg']}")
        return 1
    with SessionLocal() as db:
        user = db.query(User).filter(User.username == details.username).first()
        if not user:
            user = User(username=details.username, email=details.email)
            db.add(user)
        user.hashed_password = hash_password(details.password)
        user.roles = ALL_ROLES
        user.is_active = True
        db.commit()
    print(f"{details.username} is now an administrator.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
