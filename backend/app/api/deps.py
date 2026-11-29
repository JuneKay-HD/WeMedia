"""Shared authentication/authorization dependencies for business routes."""

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.workspace import MemberRole, User
from app.schemas.workspace import WorkspaceContext
from app.services.auth import AuthService

WRITE_ROLES = {MemberRole.OWNER.value, MemberRole.EDITOR.value}


def get_bearer_token(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Missing bearer token")
    return token.strip()


def get_current_user(
    token: str = Depends(get_bearer_token),
    session: Session = Depends(get_db),
) -> User:
    user = AuthService(session).authenticate_token(token)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token"
        )
    return user


def get_current_token(token: str = Depends(get_bearer_token)) -> str:
    return token


def require_role(*roles: MemberRole):
    """Workspace-scoped role check.

    Single-workspace MVP: the membership lookup uses the default workspace
    recorded on the resource. Resource-level ownership checks additionally
    compare task.workspace_id against the user's memberships.
    """

    allowed = {role.value for role in roles}

    def checker(
        user: User = Depends(get_current_user),
        session: Session = Depends(get_db),
    ) -> User:
        memberships = AuthService(session).memberships_for(user.id)
        if not any(m.role in allowed for m in memberships):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient workspace role",
            )
        return user

    return checker


def workspace_ids_for(session: Session, user: User) -> set[str]:
    return {m.workspace_id for m in AuthService(session).memberships_for(user.id)}


def resolve_workspace_context(
    session: Session,
    user: User,
    workspace_id: str | None,
    allowed_roles: set[str],
) -> WorkspaceContext:
    """Resolve the target workspace and check the user's role inside it.

    A user's owner role in another workspace never widens the current workspace's
    permission. Multi-workspace users must select a workspace explicitly.
    """
    memberships = AuthService(session).memberships_for(user.id)
    if not memberships:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="User has no workspace"
        )
    if workspace_id is None:
        if len({m.workspace_id for m in memberships}) > 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="workspace_required",
            )
        workspace_id = memberships[0].workspace_id
    membership = next(
        (m for m in memberships if m.workspace_id == workspace_id), None
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found"
        )
    if membership.role not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient workspace role"
        )
    return WorkspaceContext(
        workspace_id=workspace_id, user_id=user.id, role=membership.role
    )


def assert_task_access(session: Session, user: User, workspace_id: str | None) -> None:
    if workspace_id is None:
        # Legacy rows are backfilled by the migration; a missing workspace on a
        # live row is treated as inaccessible rather than public.
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No workspace")
    if workspace_id not in workspace_ids_for(session, user):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Resource not found"
        )


def get_media_user(request: Request, session: Session = Depends(get_db)) -> User:
    from app.services.media_tokens import verify_token
    token = request.query_params.get('media_token')
    if token:
        user = verify_token(session, token, request.url.path)
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid or expired media token")
        return user
    return get_current_user(get_bearer_token(request), session)
