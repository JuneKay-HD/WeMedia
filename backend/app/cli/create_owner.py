"""Create the first owner account for the default workspace.

Usage (from backend/):
    .\\.venv\\Scripts\\python.exe -m app.cli.create_owner you@example.com "Name"
Password is prompted for interactively so it never appears in shell history.
"""

import argparse
import getpass

from app.core.database import SessionLocal, engine
from app.core.schema import assert_schema_ready
from app.models.workspace import MemberRole
from app.services.auth import AuthError, AuthService


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the workspace owner account")
    parser.add_argument("email")
    parser.add_argument("display_name")
    args = parser.parse_args()
    assert_schema_ready(engine)
    password = getpass.getpass("Password (min 8 chars): ")

    with SessionLocal() as session:
        service = AuthService(session)
        try:
            user = service.create_user(
                email=args.email, display_name=args.display_name, password=password
            )
        except (AuthError, ValueError) as exc:
            raise SystemExit(f"Cannot create owner: {exc}") from exc
        workspace = service.ensure_default_workspace()
        service.add_member(workspace_id=workspace.id, user=user, role=MemberRole.OWNER)
        session.commit()
        print(f"Owner {args.email} created in workspace {workspace.id}")


if __name__ == "__main__":
    main()
